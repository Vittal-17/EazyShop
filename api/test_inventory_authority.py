import uuid
from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from .inventory_service import InventoryService
from .models import (
    CatalogBarcode,
    Category,
    InventoryMovement,
    InventoryOperation,
    InventoryReservation,
    Order,
    OrderItem,
    Payment,
    Product,
    ProductUnit,
    ProviderPaymentClaim,
    PurchaseIntent,
    User,
    Warehouse,
    WarehouseStock,
)
from .purchase_test_utils import intent_for_order


class InventoryAuthorityModelTests(TransactionTestCase):
    """Verifies data model invariants, constraints, and barcode uniqueness."""

    def setUp(self):
        self.category = Category.objects.create(name='Industrial Supplies')
        self.vendor = User.objects.create_user('inv-vendor', 'inv-vendor@example.invalid', role='seller')
        self.warehouse = InventoryService.get_default_warehouse()

    def test_warehouse_stock_tri_balance_invariants(self):
        product = Product.objects.create(
            name='Precision Bearing',
            price=Decimal('150.00'),
            stock=100,
            category=self.category,
            vendor=self.vendor,
            approval_status='approved',
        )
        stock = InventoryService.get_or_initialize_stock(self.warehouse, product)
        self.assertEqual(stock.on_hand, 100)
        self.assertEqual(stock.reserved, 0)
        self.assertEqual(stock.available_stock, 100)
        self.assertEqual(product.stock, 100)

        # Attempt on_hand < 0 must fail via database check constraint
        with self.assertRaises((IntegrityError, ValidationError)):
            with transaction.atomic():
                WarehouseStock.objects.filter(pk=stock.pk).update(on_hand=-5)

        # Attempt reserved < 0 must fail
        with self.assertRaises((IntegrityError, ValidationError)):
            with transaction.atomic():
                WarehouseStock.objects.filter(pk=stock.pk).update(reserved=-1)

        # Attempt reserved > on_hand must fail via check constraint
        with self.assertRaises((IntegrityError, ValidationError)):
            with transaction.atomic():
                WarehouseStock.objects.filter(pk=stock.pk).update(on_hand=10, reserved=20)

    def test_barcode_uniqueness_across_product_and_units(self):
        prod1 = Product.objects.create(
            name='Hydraulic Valve',
            price=Decimal('500.00'),
            stock=50,
            barcode='BAR-VALVE-01',
            sku='SKU-VALVE-01',
            vendor=self.vendor,
            approval_status='approved',
        )
        self.assertTrue(CatalogBarcode.objects.filter(barcode='BAR-VALVE-01', content_type='product').exists())

        # Duplicate barcode on another Product must fail
        prod2 = Product(
            name='Duplicate Valve',
            price=Decimal('450.00'),
            stock=10,
            barcode='BAR-VALVE-01',
            sku='SKU-VALVE-02',
            vendor=self.vendor,
        )
        with self.assertRaises((IntegrityError, ValidationError)):
            prod2.save()

        # Duplicate barcode on a ProductUnit must fail
        unit = ProductUnit(
            product=prod1,
            name='Box of 10 Valves',
            multiplier=10,
            barcode='BAR-VALVE-01',
            sku='SKU-VALVE-BOX10',
        )
        with self.assertRaises((IntegrityError, ValidationError)):
            unit.save()

        # Unique barcode on ProductUnit succeeds and claims CatalogBarcode
        unit.barcode = 'BAR-VALVE-BOX10'
        unit.save()
        self.assertTrue(CatalogBarcode.objects.filter(barcode='BAR-VALVE-BOX10', content_type='product_unit').exists())

        # Updating product barcode cleans up old CatalogBarcode entry
        prod1.barcode = 'BAR-VALVE-01-NEW'
        prod1.save()
        self.assertFalse(CatalogBarcode.objects.filter(barcode='BAR-VALVE-01').exists())
        self.assertTrue(CatalogBarcode.objects.filter(barcode='BAR-VALVE-01-NEW', content_type='product').exists())

        # Deleting unit cleans up its barcode
        unit.delete()
        self.assertFalse(CatalogBarcode.objects.filter(barcode='BAR-VALVE-BOX10').exists())


class InventoryCheckoutAndFulfillmentLifecycleTests(APITestCase):
    """End-to-end checkout, cancellation, refund reversal, and dispatch verification."""

    def setUp(self):
        self.buyer = User.objects.create_user('b2b-buyer', 'buyer@example.invalid', wallet_balance=Decimal('2000.00'))
        self.seller = User.objects.create_user('b2b-seller', 'seller@example.invalid', role='seller')
        self.product_a = Product.objects.create(
            name='Steel Bolts Pack',
            price=Decimal('100.00'),
            stock=20,
            vendor=self.seller,
            approval_status='approved',
        )
        self.product_b = Product.objects.create(
            name='Hex Nuts Pack',
            price=Decimal('50.00'),
            stock=30,
            vendor=self.seller,
            approval_status='approved',
        )
        self.warehouse = InventoryService.get_default_warehouse()
        # Initialize stock in demo warehouse
        InventoryService.get_or_initialize_stock(self.warehouse, self.product_a)
        InventoryService.get_or_initialize_stock(self.warehouse, self.product_b)

        self.gateway_patch = patch('api.views.razorpay.Client')
        self.gateway_mock = self.gateway_patch.start()

        def mock_order_create(data=None, **kwargs):
            data = data or {}
            return {
                'id': f"order_rzp_{uuid.uuid4().hex[:8]}",
                'amount': data.get('amount', 5000),
                'currency': data.get('currency', 'INR'),
            }

        self.gateway_mock.return_value.order.create.side_effect = mock_order_create
        self.addCleanup(self.gateway_patch.stop)

    def test_checkout_creates_durable_reservations_and_projects_stock(self):
        self.client.force_authenticate(self.buyer)
        response = self.client.post('/api/orders/create-razorpay-order/', {
            'shipping_address': 'Factory 7, Industrial Area',
            'contact_phone': '9876543210',
            'order_items': [
                {'product': self.product_a.pk, 'quantity': 5},
                {'product': self.product_b.pk, 'quantity': 10},
            ],
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        order_id = response.data['order_id']
        order = Order.objects.get(pk=order_id)

        # Verify Order & Items were created
        self.assertEqual(order.order_items.count(), 2)

        # Verify durable reservations were created linking order items to warehouse stock
        reservations = list(InventoryReservation.objects.filter(order=order))
        self.assertEqual(len(reservations), 2)
        for res in reservations:
            self.assertEqual(res.status, 'reserved')
            self.assertEqual(res.warehouse, self.warehouse)
            self.assertEqual(res.line_identity, f"RES-{order.id}-{res.order_item_id}")

        # Verify WarehouseStock reflects reservation
        stock_a = WarehouseStock.objects.get(warehouse=self.warehouse, product=self.product_a)
        self.assertEqual(stock_a.on_hand, 20)
        self.assertEqual(stock_a.reserved, 5)
        self.assertEqual(stock_a.available_stock, 15)

        stock_b = WarehouseStock.objects.get(warehouse=self.warehouse, product=self.product_b)
        self.assertEqual(stock_b.on_hand, 30)
        self.assertEqual(stock_b.reserved, 10)
        self.assertEqual(stock_b.available_stock, 20)

        # Verify Product.stock projection matches available stock
        self.product_a.refresh_from_db()
        self.product_b.refresh_from_db()
        self.assertEqual(self.product_a.stock, 15)
        self.assertEqual(self.product_b.stock, 20)

    def test_checkout_insufficient_stock_fails_closed(self):
        self.client.force_authenticate(self.buyer)
        response = self.client.post('/api/orders/create-razorpay-order/', {
            'shipping_address': 'Factory 7, Industrial Area',
            'contact_phone': '9876543210',
            'order_items': [
                {'product': self.product_a.pk, 'quantity': 999},  # exceeds available stock (20)
            ],
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Order.objects.exists())
        self.assertFalse(InventoryReservation.objects.exists())

        # Stock unchanged
        stock_a = WarehouseStock.objects.get(warehouse=self.warehouse, product=self.product_a)
        self.assertEqual(stock_a.on_hand, 20)
        self.assertEqual(stock_a.reserved, 0)
        self.product_a.refresh_from_db()
        self.assertEqual(self.product_a.stock, 20)

    def test_checkout_idempotency_replay_returns_existing_reservations(self):
        self.client.force_authenticate(self.buyer)
        req_payload = {
            'idempotency_key': 'b2b-idem-key-100',
            'shipping_address': 'Factory 7, Industrial Area',
            'contact_phone': '9876543210',
            'order_items': [
                {'product': self.product_a.pk, 'quantity': 4},
            ],
        }
        res1 = self.client.post('/api/orders/create-razorpay-order/', req_payload, format='json')
        self.assertEqual(res1.status_code, status.HTTP_201_CREATED)
        order_id = res1.data['order_id']

        # Exact retry with same idempotency key
        res2 = self.client.post('/api/orders/create-razorpay-order/', req_payload, format='json')
        self.assertEqual(res2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res2.data['order_id'], order_id)

        # Assert no duplicate reservations or double stock deduction
        self.assertEqual(InventoryReservation.objects.filter(order_id=order_id).count(), 1)
        stock_a = WarehouseStock.objects.get(warehouse=self.warehouse, product=self.product_a)
        self.assertEqual(stock_a.reserved, 4)
        self.assertEqual(stock_a.available_stock, 16)
        self.product_a.refresh_from_db()
        self.assertEqual(self.product_a.stock, 16)

    def test_order_cancellation_releases_reservations_and_restores_available_stock(self):
        self.client.force_authenticate(self.buyer)
        res = self.client.post('/api/orders/create-razorpay-order/', {
            'shipping_address': 'Cancel Test St',
            'contact_phone': '9876543210',
            'order_items': [{'product': self.product_a.pk, 'quantity': 5}],
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        order_id = res.data['order_id']
        order = Order.objects.get(pk=order_id)

        # Cancel the order
        cancel_res = self.client.post(f'/api/orders/{order.id}/cancel/')
        self.assertEqual(cancel_res.status_code, status.HTTP_200_OK)

        order.refresh_from_db()
        self.assertEqual(order.status, 'cancelled')

        # Reservation is released
        res_record = InventoryReservation.objects.get(order=order)
        self.assertEqual(res_record.status, 'released')

        # Stock reserved is cleared back to 0, available stock restored to 20
        stock_a = WarehouseStock.objects.get(warehouse=self.warehouse, product=self.product_a)
        self.assertEqual(stock_a.on_hand, 20)
        self.assertEqual(stock_a.reserved, 0)
        self.assertEqual(stock_a.available_stock, 20)

        self.product_a.refresh_from_db()
        self.assertEqual(self.product_a.stock, 20)

    def test_full_order_dispatch_consumes_reservations_and_records_movements(self):
        self.client.force_authenticate(self.buyer)
        res = self.client.post('/api/orders/create-razorpay-order/', {
            'shipping_address': 'Dispatch Warehouse 1',
            'contact_phone': '9876543210',
            'use_wallet': True,  # Fully paid with wallet to establish verified settlement
            'order_items': [{'product': self.product_a.pk, 'quantity': 5}],
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        order_id = res.data['order_id']
        order = Order.objects.get(pk=order_id)

        # Order settled via wallet -> status is 'processing', settlement verified
        self.assertEqual(order.status, 'processing')
        order.require_verified_settlement()

        # Admin / staff advances order to 'shipped' (dispatch)
        from .fulfillment import fulfill_order
        fulfill_order(order.pk, 'shipped')

        order.refresh_from_db()
        self.assertEqual(order.status, 'shipped')

        # Reservation must be marked consumed
        reservation = InventoryReservation.objects.get(order=order)
        self.assertEqual(reservation.status, 'consumed')

        # Physical on_hand decrements from 20 to 15, reserved decrements from 5 to 0
        stock_a = WarehouseStock.objects.get(warehouse=self.warehouse, product=self.product_a)
        self.assertEqual(stock_a.on_hand, 15)
        self.assertEqual(stock_a.reserved, 0)
        self.assertEqual(stock_a.available_stock, 15)

        # Available stock projection does NOT double-decrement
        self.product_a.refresh_from_db()
        self.assertEqual(self.product_a.stock, 15)

        # Append-only InventoryMovement record created
        movement = InventoryMovement.objects.get(order=order, product=self.product_a)
        self.assertEqual(movement.movement_type, 'DISPATCH')
        self.assertEqual(movement.quantity, -5)
        self.assertEqual(movement.balance_after, 15)
        self.assertEqual(movement.warehouse, self.warehouse)

    def test_dispatch_unsettled_order_fails_closed(self):
        # Create an unpaid order without settlement
        order = Order.objects.create(
            user=self.buyer,
            total_price=Decimal('100.00'),
            status='pending_payment',
            shipping_address='Unpaid St',
        )
        item = OrderItem.objects.create(
            order=order, product=self.product_a, quantity=1, price=Decimal('100.00'), status='pending'
        )

        from .fulfillment import fulfill_order
        with self.assertRaises(ValidationError):
            fulfill_order(order.pk, 'shipped')

        # Stock untouched
        stock_a = WarehouseStock.objects.get(warehouse=self.warehouse, product=self.product_a)
        self.assertEqual(stock_a.on_hand, 20)
        self.assertEqual(stock_a.reserved, 0)

    def test_stock_adjustment_via_inventory_service(self):
        # Inbound receipt of 30 additional units
        InventoryService.adjust_stock(self.product_a, delta_on_hand=30, reason='inbound_shipment_receipt')
        stock_a = WarehouseStock.objects.get(warehouse=self.warehouse, product=self.product_a)
        self.assertEqual(stock_a.on_hand, 50)
        self.assertEqual(stock_a.reserved, 0)
        self.assertEqual(stock_a.available_stock, 50)

        self.product_a.refresh_from_db()
        self.assertEqual(self.product_a.stock, 50)

        # Check movement ledger
        movement = InventoryMovement.objects.filter(product=self.product_a, movement_type='INBOUND').latest('created_at')
        self.assertEqual(movement.quantity, 30)
        self.assertEqual(movement.balance_after, 50)
