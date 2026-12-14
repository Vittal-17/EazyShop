import logging
from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import (
    InventoryMovement,
    InventoryOperation,
    InventoryReservation,
    Order,
    OrderItem,
    Product,
    Warehouse,
    WarehouseStock,
)

logger = logging.getLogger(__name__)

DEFAULT_WAREHOUSE_CODE = 'DEMO-WH-01'


class InventoryService:
    """
    Authoritative single-source inventory service for EazyShop B2B.

    Invariants:
    1. WarehouseStock is the sole source of truth for physical stock.
    2. Product.stock is an atomic projection of available quantity: (on_hand - reserved).
    3. Tri-balance invariant: on_hand >= reserved >= 0.
    4. Checkout creates durable reservations (line_identity=RES-{order_id}-{item_id}).
    5. Dispatch decrements on_hand and reserved; available stock (Product.stock) is unchanged.
    6. Cancellation and refund reversals release reservations (reserved -= qty), restoring available stock.
    7. Strict lock hierarchy:
       Order -> PurchaseIntent -> User -> Product (asc) -> WarehouseStock (asc) -> InventoryReservation -> OrderItem
    """

    @classmethod
    def get_default_warehouse(cls):
        """Returns the primary demo warehouse, creating it if needed."""
        warehouse, _ = Warehouse.objects.get_or_create(
            code=DEFAULT_WAREHOUSE_CODE,
            defaults={
                'name': 'Demo Central Warehouse',
                'is_default': True,
                'is_active': True,
                'address': 'Demo Logistics Hub 1, Sector 4, Bangalore',
            }
        )
        return warehouse

    @classmethod
    def get_or_initialize_stock(cls, warehouse, product):
        """
        Retrieves or initializes WarehouseStock for a given product and warehouse.
        Locks the WarehouseStock row if inside an active transaction.
        """
        in_tx = transaction.get_connection().in_atomic_block
        qs = WarehouseStock.objects.select_for_update() if in_tx else WarehouseStock.objects.all()
        stock = qs.filter(warehouse=warehouse, product=product).first()
        if not stock:
            initial_on_hand = max(0, product.stock)
            if in_tx:
                stock, _ = WarehouseStock.objects.select_for_update().get_or_create(
                    warehouse=warehouse,
                    product=product,
                    defaults={'on_hand': initial_on_hand, 'reserved': 0}
                )
            else:
                stock, _ = WarehouseStock.objects.get_or_create(
                    warehouse=warehouse,
                    product=product,
                    defaults={'on_hand': initial_on_hand, 'reserved': 0}
                )
        return stock

    @classmethod
    def initialize_product_stock(cls, product, initial_stock=0, warehouse=None):
        """Initializes warehouse stock when a product is created."""
        warehouse = warehouse or cls.get_default_warehouse()
        qty = max(0, int(initial_stock))
        with transaction.atomic():
            stock, created = WarehouseStock.objects.select_for_update().get_or_create(
                warehouse=warehouse,
                product=product,
                defaults={'on_hand': qty, 'reserved': 0}
            )
            if not created and stock.on_hand != qty:
                stock.on_hand = qty
                stock.save(update_fields=['on_hand', 'updated_at'])
            if qty > 0:
                InventoryMovement.objects.create(
                    warehouse=warehouse,
                    product=product,
                    movement_type='INBOUND',
                    quantity=qty,
                    balance_after=qty,
                    metadata={'reason': 'product_initialization'}
                )
            product.stock = stock.available_stock
            product.save(update_fields=['stock'])
            return stock

    @classmethod
    def adjust_stock(cls, product, delta_on_hand, warehouse=None, reason='manual_adjustment', user=None):
        """
        Adjusts on-hand inventory for a product.
        Updates WarehouseStock.on_hand and projects to Product.stock.
        Creates an append-only InventoryMovement record.
        """
        warehouse = warehouse or cls.get_default_warehouse()
        delta = int(delta_on_hand)
        if delta == 0:
            return cls.get_or_initialize_stock(warehouse, product)

        with transaction.atomic():
            p = Product.objects.select_for_update().get(pk=product.pk)
            stock = cls.get_or_initialize_stock(warehouse, p)

            new_on_hand = stock.on_hand + delta
            if new_on_hand < 0:
                raise ValidationError(
                    f"Cannot reduce stock below 0. Current on_hand={stock.on_hand}, delta={delta}."
                )
            if new_on_hand < stock.reserved:
                raise ValidationError(
                    f"Cannot reduce stock below active reservations ({stock.reserved}). "
                    f"Resulting on_hand would be {new_on_hand}."
                )

            stock.on_hand = new_on_hand
            stock.save(update_fields=['on_hand', 'updated_at'])

            p.stock = stock.available_stock
            p.save(update_fields=['stock'])

            operation = InventoryOperation.objects.create(
                operation_type='ADJUST',
                status='completed',
                reference=f"PROD-{p.id}",
                metadata={'reason': reason, 'user_id': user.id if user else None}
            )

            InventoryMovement.objects.create(
                warehouse=warehouse,
                product=p,
                movement_type='INBOUND' if delta > 0 else 'ADJUSTMENT',
                quantity=delta,
                balance_after=stock.on_hand,
                operation=operation,
                metadata={'reason': reason}
            )

            return stock

    @classmethod
    def set_product_stock(cls, product, target_available_stock, warehouse=None, reason='admin_update'):
        """
        Sets target available stock by adjusting on_hand so that (on_hand - reserved) == target.
        """
        warehouse = warehouse or cls.get_default_warehouse()
        target = max(0, int(target_available_stock))
        with transaction.atomic():
            p = Product.objects.select_for_update().get(pk=product.pk)
            stock = cls.get_or_initialize_stock(warehouse, p)
            target_on_hand = target + stock.reserved
            delta = target_on_hand - stock.on_hand
            return cls.adjust_stock(p, delta, warehouse=warehouse, reason=reason)

    @classmethod
    @transaction.atomic
    def reserve_order_inventory(cls, order, warehouse=None, idempotency_key=None, terms=None):
        """
        Reserves stock for an order's items atomically.

        Strict Lock Order:
        Order -> (PurchaseIntent) -> (User) -> Product (asc PK) -> WarehouseStock (asc product PK) -> InventoryReservation

        Behavior:
        - If idempotency_key is given and operation is completed: returns existing reservations.
        - Checks available stock (on_hand - reserved >= requested_qty).
        - Creates durable InventoryReservation (line_identity=RES-{order.id}-{item.id}).
        - Increments WarehouseStock.reserved.
        - Decrements Product.stock (projection).
        - Tri-balance invariant maintained: on_hand >= reserved >= 0.
        """
        warehouse = warehouse or cls.get_default_warehouse()

        operation = None
        if idempotency_key:
            operation = InventoryOperation.objects.filter(
                idempotency_key=idempotency_key, operation_type='RESERVE'
            ).first()
            if operation:
                if operation.status == 'completed':
                    if terms and operation.request_fingerprint:
                        from .purchase_requests import request_fingerprint
                        current_fp = request_fingerprint(terms)
                        if operation.request_fingerprint != current_fp:
                            raise ValidationError("Idempotency key reused with different terms.")
                    return list(InventoryReservation.objects.filter(order=order))
                elif operation.status == 'failed':
                    raise ValidationError("Prior reservation attempt failed for this idempotency key.")

        # Ensure order items exist
        items = list(order.order_items.exclude(status='cancelled').select_related('product').order_by('pk'))
        if not items:
            raise ValidationError("Order has no active items to reserve.")

        # Aggregate requested quantities per product
        product_quantities = defaultdict(int)
        for item in items:
            if not item.product_id:
                continue
            if item.quantity <= 0:
                raise ValidationError(f"Invalid quantity {item.quantity} for order item {item.id}.")
            product_quantities[item.product_id] += item.quantity

        sorted_product_ids = sorted(product_quantities.keys())
        if not sorted_product_ids:
            return []

        # Lock Products in deterministic ascending order
        products = {
            p.id: p for p in Product.objects.select_for_update().filter(id__in=sorted_product_ids).order_by('id')
        }
        if len(products) != len(sorted_product_ids):
            raise ValidationError("One or more products in order are unavailable.")

        # Lock WarehouseStock in deterministic ascending product ID order
        stocks = {
            s.product_id: s for s in WarehouseStock.objects.select_for_update().filter(
                warehouse=warehouse, product_id__in=sorted_product_ids
            ).order_by('product_id')
        }
        for pid in sorted_product_ids:
            if pid not in stocks:
                p = products[pid]
                stocks[pid] = WarehouseStock.objects.select_for_update().create(
                    warehouse=warehouse, product=p, on_hand=p.stock, reserved=0
                )

        # Check stock availability against authoritative (on_hand - reserved)
        for pid in sorted_product_ids:
            p = products[pid]
            stock = stocks[pid]
            needed = product_quantities[pid]
            available = stock.on_hand - stock.reserved
            if available < needed:
                raise ValidationError(
                    f"Insufficient stock for '{p.name}'. Requested {needed}, available {available}."
                )

        # Create InventoryOperation record
        fp = None
        if terms:
            from .purchase_requests import request_fingerprint
            fp = request_fingerprint(terms)

        if not operation:
            operation = InventoryOperation.objects.create(
                operation_type='RESERVE',
                idempotency_key=idempotency_key,
                request_fingerprint=fp,
                status='pending',
                reference=f"ORDER-{order.id}",
                metadata={'warehouse_code': warehouse.code, 'total_items': len(items)}
            )

        reservations = []
        for item in items:
            if not item.product_id:
                continue
            line_identity = f"RES-{order.id}-{item.id}"
            res = InventoryReservation.objects.select_for_update().filter(order_item=item).first()
            if not res:
                res = InventoryReservation.objects.create(
                    order=order,
                    order_item=item,
                    warehouse=warehouse,
                    product=products[item.product_id],
                    quantity=item.quantity,
                    status='reserved',
                    line_identity=line_identity,
                    operation=operation,
                )
            reservations.append(res)

        # Commit stock mutation: increment reserved, update Product.stock projection
        for pid in sorted_product_ids:
            stock = stocks[pid]
            p = products[pid]
            needed = product_quantities[pid]
            stock.reserved += needed
            stock.save(update_fields=['reserved', 'updated_at'])

            p.stock = stock.on_hand - stock.reserved
            p.save(update_fields=['stock'])

        operation.status = 'completed'
        operation.save(update_fields=['status'])

        return reservations

    @classmethod
    @transaction.atomic
    def release_order_inventory(cls, order, items=None, reason='cancellation', idempotency_key=None):
        """
        Releases reserved inventory back to the available pool.
        Called on order cancellation or full refund reversal.

        Strict Lock Order:
        Order -> (PurchaseIntent) -> (User) -> Product (asc PK) -> WarehouseStock (asc product PK) -> InventoryReservation

        Behavior:
        - Decrements WarehouseStock.reserved.
        - Physical on_hand is untouched.
        - Product.stock available projection increases (on_hand - reserved).
        - Changes InventoryReservation status to 'released'.
        - If an item was created outside reservation (legacy fixture), safely restores on_hand once.
        """
        reservations = list(
            InventoryReservation.objects.select_for_update().filter(order=order, status='reserved')
        )

        prev_release = InventoryOperation.objects.filter(
            reference=f"ORDER-{order.id}", operation_type='RELEASE', status='completed'
        ).exists()

        if items is not None:
            order_items = list(items)
        else:
            order_items = list(order.order_items.exclude(status='cancelled').select_related('product'))
            if not order_items and not prev_release:
                order_items = list(order.order_items.select_related('product'))

        reserved_item_ids = {r.order_item_id for r in reservations}
        unreserved_items = [it for it in order_items if it.product_id and it.id not in reserved_item_ids] if not prev_release else []

        all_product_ids = sorted({r.product_id for r in reservations} | {it.product_id for it in unreserved_items})
        if not all_product_ids:
            return []

        # Lock products in ascending order
        products = {
            p.id: p for p in Product.objects.select_for_update().filter(id__in=all_product_ids).order_by('id')
        }

        # Warehouses involved
        warehouse = cls.get_default_warehouse()
        stocks = {
            s.product_id: s for s in WarehouseStock.objects.select_for_update().filter(
                warehouse=warehouse, product_id__in=all_product_ids
            ).order_by('product_id')
        }
        for pid in all_product_ids:
            if pid not in stocks:
                p = products[pid]
                stocks[pid] = WarehouseStock.objects.select_for_update().create(
                    warehouse=warehouse, product=p, on_hand=p.stock, reserved=0
                )

        # 1. Release active reservations
        reserved_by_product = defaultdict(int)
        for res in reservations:
            res.status = 'released'
            res.save(update_fields=['status', 'updated_at'])
            reserved_by_product[res.product_id] += res.quantity

        for pid, qty in reserved_by_product.items():
            stock = stocks[pid]
            p = products[pid]
            stock.reserved = max(0, stock.reserved - qty)
            stock.save(update_fields=['reserved', 'updated_at'])
            p.stock = stock.on_hand - stock.reserved
            p.save(update_fields=['stock'])

        # 2. Handle unreserved legacy items (restore stock)
        unreserved_by_product = defaultdict(int)
        for it in unreserved_items:
            unreserved_by_product[it.product_id] += it.quantity

        for pid, qty in unreserved_by_product.items():
            stock = stocks[pid]
            p = products[pid]
            stock.on_hand += qty
            stock.save(update_fields=['on_hand', 'updated_at'])
            p.stock = stock.on_hand - stock.reserved
            p.save(update_fields=['stock'])

        InventoryOperation.objects.create(
            operation_type='RELEASE',
            idempotency_key=idempotency_key,
            status='completed',
            reference=f"ORDER-{order.id}",
            metadata={'reason': reason, 'released_reservations': len(reservations)}
        )

        return reservations

    @classmethod
    @transaction.atomic
    def dispatch_order_inventory(cls, order, warehouse=None, items=None, idempotency_key=None,
                                 tracking_number=None, carrier=None):
        """
        Physically dispatches reserved inventory for order items.
        Must be called only after verified payment settlement!

        Strict Lock Order:
        Order -> (PurchaseIntent) -> (User) -> Product (asc PK) -> WarehouseStock (asc product PK) -> InventoryReservation

        Behavior:
        - Fails closed if any item with a product has no active reservation.
        - Decrements WarehouseStock.on_hand and WarehouseStock.reserved in lockstep.
        - Product.stock is NOT decremented again (was already reserved at checkout).
        - Changes InventoryReservation status to 'consumed'.
        - Creates append-only InventoryMovement record with negative quantity.
        """
        order.require_verified_settlement()
        warehouse = warehouse or cls.get_default_warehouse()

        if items is None:
            target_items = list(order.order_items.exclude(status='cancelled').select_related('product'))
        else:
            target_items = list(items)

        items_with_products = [it for it in target_items if it.product_id is not None]
        if not items_with_products:
            return []

        # Lock reservations
        item_ids = [it.id for it in items_with_products]
        reservations = list(
            InventoryReservation.objects.select_for_update().filter(order_item_id__in=item_ids)
        )
        res_by_item = {r.order_item_id: r for r in reservations}

        # Validate reservations: fail closed on missing or unreserved states
        items_to_dispatch = []
        for it in items_with_products:
            res = res_by_item.get(it.id)
            if not res:
                raise ValidationError(f"Cannot dispatch order item {it.id}: no inventory reservation exists.")
            if res.status == 'consumed':
                # Already dispatched idempotently
                continue
            if res.status != 'reserved':
                raise ValidationError(
                    f"Cannot dispatch order item {it.id}: reservation is '{res.status}', expected 'reserved'."
                )
            items_to_dispatch.append((it, res))

        if not items_to_dispatch:
            return []

        product_ids = sorted({it.product_id for it, _ in items_to_dispatch})

        # Lock products in ascending order
        products = {
            p.id: p for p in Product.objects.select_for_update().filter(id__in=product_ids).order_by('id')
        }

        # Lock WarehouseStock in ascending product PK order
        stocks = {
            s.product_id: s for s in WarehouseStock.objects.select_for_update().filter(
                warehouse=warehouse, product_id__in=product_ids
            ).order_by('product_id')
        }

        operation = InventoryOperation.objects.create(
            operation_type='DISPATCH',
            idempotency_key=idempotency_key,
            status='completed',
            reference=f"ORDER-{order.id}",
            metadata={'carrier': carrier, 'tracking_number': tracking_number, 'item_count': len(items_to_dispatch)}
        )

        dispatched_reservations = []
        for item, res in items_to_dispatch:
            stock = stocks.get(item.product_id)
            if not stock:
                raise ValidationError(f"Missing warehouse stock record for product {item.product_id}.")

            if stock.on_hand < res.quantity or stock.reserved < res.quantity:
                raise ValidationError(
                    f"Corrupted warehouse stock for product {item.product_id}: "
                    f"on_hand={stock.on_hand}, reserved={stock.reserved}, dispatch={res.quantity}."
                )

            # Consume reservation
            stock.on_hand -= res.quantity
            stock.reserved -= res.quantity
            stock.save(update_fields=['on_hand', 'reserved', 'updated_at'])

            res.status = 'consumed'
            res.save(update_fields=['status', 'updated_at'])

            # Available stock (Product.stock) stays identical: (on_hand - qty) - (reserved - qty) == on_hand - reserved.
            # Record physical dispatch movement
            InventoryMovement.objects.create(
                warehouse=warehouse,
                product=products[item.product_id],
                movement_type='DISPATCH',
                quantity=-res.quantity,
                balance_after=stock.on_hand,
                order=order,
                order_item=item,
                operation=operation,
                metadata={'tracking_number': tracking_number, 'carrier': carrier}
            )

            dispatched_reservations.append(res)

        return dispatched_reservations
