# EazyShop → STOQIFY B2B: Corrected Audit, Backend Contract & P0 Migration Plan
## Findings-only. Read-only source inspection; no implementation, no file modifications.

**Branch under review:** `demo/b2b-stoqify-2026-11-14` (checked out and inspected).
**Audit date:** 2026-11-09. **Authoritative sources inspected:** `api/models.py`, `api/views.py`, `api/serializers.py`, `api/permissions.py`, `api/authenticate.py`, `api/purchase_requests.py`, `api/settlement.py`, `api/refunds.py`, `api/fulfillment.py`, `api/utils/idempotency.py`, `api/admin.py`, `ecommerce_platform/settings.py`, `ecommerce_platform/database.py`, `ecommerce_platform/environment.py`, `ecommerce_platform/test_runner.py`, `api/urls.py`, `api/throttles.py`, `api/utils/async_tasks.py`, `api/email_service.py`, all `api/migrations/0001–0028/*.py`, test suites, `.env.*` files, `compose.yaml`, `docker/postgres/init.sql`, `scripts/setup_local_db.py`, `frontend/src/**`, `docs/`.

---

## 0. EXECUTIVE SUMMARY — KEY FINDINGS UPFRONT (WITH CORRECTIONS TO THE FIRST DRAFT)

### 0.1 The critical finding
**There is no STOQIFY, B2B, wholesale, Tauri, or demo-specific code in this repository.** A full-text search for `stoqify`, `Stoqify`, `b2b`, `B2B`, `WHOLESALE`, `wholesale`, `MOQ`, `moq`, `customer_group`, `CustomerGroup`, `price_list`, `tier`, `bulk` across the entire source tree returns only incidental matches inside vendored third-party files (pip/ruff dist-info SBOMs, Python stdlib vendored copies, a minified React build). The `demo/b2b-stoqify-2026-11-14` branch name is a **nominal target branch**. Its 108-file delta vs `main` (+16,468 / −3,478) is the November 2026 hardening/PostgreSQL-isolation patch (AUDIT_REPORT.md, REMEDIATION_PLAYBOOK.md, TEST_MATRIX.md, VERIFICATION_REPORT.md, migrations 0025–0028, dual-mode auth, CSRF hardening, server-side pricing/stock reservation, isolated test DB posture, frontend test polish) — **not** B2B/STOQIFY work.

**Implication for the November 14 demo:** the deliverable is a plan-plus-proof. Everything below is derived from actual source. The one item that remains genuinely speculative is the **TOQIFY desktop client contract**; every backend contract in §6 is derived from DRF action behavior and the existing EazyShop permission surface, not from assumptions about the desktop.

### 0.2 Corrections to the first draft (v1 issues)
| v1 claim | Actual source | Corrected statement |
|---|---|---|
| OrderViewSet has list/retrieve/update only | `api/views.py:571`: `mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet` | **create, list, retrieve, update, partial_update** are exposed. **destroy is NOT exposed** (no DestroyModelMixin). The `cancel` action (lines 668–799) and the `admin-all` list (lines 601–609) are the only additional endpoints. Status change (`PATCH/PUT /orders/{id}/`) routes through `update()` and requires staff (`can_manage_orders`, line 563) when the user owns the order. |
| Product/Category/Coupon views "admin-only write" | `ProductViewSet.permission_classes = [IsProductOwnerOrAdmin]` (line 485); `CategoryViewSet` = `IsAdminUserOrReadOnly`; `CouponViewSet` = `IsAdminUser` | Writes are **not** admin-only across the board: Product writes are product-owner-or-admin (vendor/seller scope); Category write is admin-only; Coupon write is admin-only. B2B storefront must reapply these gates with its own role set. |
| Staff fulfill via an admin action only | `fulfill_order()` is a plain module function called by `OrderViewSet.update()` (line 634) and by the `VendorSalesViewSet.update_status` admin action (line 1288) | Fulfillment is **not** admin-action-only: any user with `can_manage_orders()` (role=`admin` or staff+`change_order` perm) can transition a status via the OrderViewSet. This is the exact gate the new staff scope must re-implement — do not create a parallel fulfillment primitive. |
| "No stock_reservation table" | Confirmed: no `stock_reservation`, `inventory_ledger`, `warehouse_stock`, `supplier`, `purchase_order`, `goods_receipt`, `shipment`, `price_tier`, `wholesale_price`, `b2b_customer_profile`, `staff_device`, or `StaffJWTAuthentication` exists in the codebase | All of these are **proposed additions** for the B2B contract. The existing reservation mechanism is purely **checkout stock decrement on Product.stock** (views.py ~888–896) plus the `PurchaseIntent` intent row — no separate ledger. |
| Manual orders would need "wallet-style internal purpose" | `PurchaseIntent.purpose` choices = `('merchandise',)` and `('gift_card',)` only (models.py ~535); `create_provider_order()` always calls Razorpay | A manual order cannot reuse the gateway flow. Two options exist: (a) create a third `purpose='manual'` (requires migration 0029, new `ProviderPaymentClaim` semantics), or (b) create the order with `status='pending'` (no payment intent) and a later staff payment posting. Both are analyzed in §7. |
| Gift cards are "not reviews" | `GiftCard`/`GiftCardTransaction` are a **separate** financial model with `ISSUE/REDEEM/REFUND` ledger entries; reviews live in the `Review` model | The earlier draft understated the gift-card engine. It is a mature mint/redemption/refund flow (migrations 0019–0027 cover wallet + gift card migration quarantine) and is a stronger candidate for reuse than "promo channel". |
| Staff endpoint PATCH vs PUT distinction | DRF `ModelViewSet` exposes both `update` (PUT) and `partial_update` (PATCH) via `UpdateModelMixin` | Both HTTP methods are exposed for any ModelViewSet-backed staff resource. The B2B contract below derives each endpoint from the actual mixin base, not from a design preference. |

### 0.3 Bottom line
EazyShop is a fully functional single-vendor marketplace whose financial engine (Razorpay capture, wallet split-pay, gift-card mint/redempt/refund, intent-based settlement with cumulative refund evidence, pessimistic row locks, CSRF-authenticated cookie/bearer auth, role-gated tenancy) is **90% reusable as the backend** for a one-business B2B storefront integrated with a separate STOQIFY Tauri v2 desktop. The gap between the existing marketplace and a staff-operated wholesale store is a bounded surface: (a) retire vendor/product-approval/seller-facing surfaces, (b) add wholesale pricing, inbound procurement, manual outbound sales, and shipment state machinery, (c) add a server-only staff API surface guarded by per-operation scopes, (d) wire the separate STOQIFY desktop into that surface. **None** of the five invariants in the user's mandate (hardened auth, Razorpay settlement, refunds, stock reservation, concurrency) requires re-implementation — they exist and are test-covered. The STOQIFY desktop itself is not in this workspace; its contract is defined as a proposed interface in §6 that STOQIFY engineers can validate before writing a single line of Rust.

### 0.4 Demo reality check
The EazyShop-side work is **fully achievable by Nov 14** without any STOQIFY source: isolated B2B PostgreSQL, additive migrations 0029–0033, the staff scope-gated API surface, manual outbound sales, PO/receipt, wholesale pricing, ledger-first stock writes, and a complete regression test suite. What is genuinely blocked is the **Tauri desktop application** itself and any decision that must be informed by STOQIFY's actual features. Per the constraints, **P0 now includes the EazyShop↔STOQIFY order/fulfillment integration contracts** (derived below, not implemented), and the actual desktop wiring is marked with explicit `[STOQIFY REPO NEEDED]` blockers rather than being assumed done.

---

## 1. CODEBASE INVENTORY & AFFECTED FILES

### 1.1 Branch topology (verified)
| Reference | Relationship to demo branch | Content |
|---|---|---|
| `main` | merge base (`f0aaf08`, pre-release/v1.8.1) | Marketplace 1.8.x |
| `demo/b2b-stoqify-2026-11-14` | **current head; child of `main`** | 2026 hardening patch + isolated-PostgreSQL posture; nominal B2B target branch |
| `feat/security-hardening` | sibling; contains commits merged into demo | SEC-01 admin deletion guards, SEC-02 vendor product isolation, dual-mode auth, CSRF, server-side pricing & stock reservation (FIN-01/05/09) |
| `feat/dynamic-dual-auth` | sibling | cookie+JWT dual-mode, dynamic SameSite/Secure |
| `pre-release/v1.8.0 / v1.8.1` | release tags | 1.8.0 wallet+Razorpay+gift-card+invoice; 1.8.1 BOLA/N+1 fix in `OrderItemViewSet` |
| `temp`, `bolt-*`, `sentinel/*`, `ux/*` (remote) | orphaned experiments | audit only |

**The demo branch is exactly one commit behind `main`.** `git log --oneline main | head` shows the demo head commits are a superset: the merge base is `f0aaf08`; `main` has `823e0b0` (BOLA/N+1 fix) plus the November hardening series on top. The demo branch therefore contains the newest auth/security/purchase-intent work.

### 1.2 Demo-branch files implicated in a B2B-conversion surface

**Backend core**
- `api/models.py` — 619 lines. User (`role` ∈ {`user`, `seller`, `admin`}, `wallet_balance`), Address, Category, Product (`vendor`, `approval_status`, `stock`, indexes `product_catalog_idx`/`product_cat_status_idx`/`product_vendor_status_idx`), Cart/CartItem (unique cart+product), Order (statuses; FULFILLABLE_STATUSES = paid/processing/shipped/delivered; `require_verified_settlement`), OrderItem (statuses pending→shipped→delivered, vendor, 10/90 fee split), Payment (`razorpay`/`wallet`), WalletTransaction ledger, GiftCard/GiftCardTransaction, AdminLog, and migrations 0025–0028 tables: **PurchaseIntent** (purpose/order/gift_card/provider_order_id/expected_amount/wallet_amount/wallet_debit/idempotency_key/request_fingerprint/state), **ProviderPaymentClaim** (PK=payment_id, OneToOne intent), **ProviderEvent** (PK=body SHA-256), **ProviderRefund** (PK=refund_id, FK claim, provider_cumulative).
- `api/views.py` — 1,802 lines. `UserViewSet` (list self; update self with OTP gate on password/phone; admin-only destroy with last-admin guard), `RegisterView`, `CSRFTokenView`, `CookieTokenObtainPairView`, `CookieTokenRefreshView`, `LogoutView`, `PasswordReset*` views, `AddressViewSet`, `CategoryViewSet`, `ProductViewSet` (owner/admin write, `approve` admin action), `ReviewViewSet`, `WishlistViewSet`, `CartViewSet`/`CartItemViewSet`, `OrderViewSet` (list/retrieve/update/partial_update + `admin-all` GET admin-only + `cancel` POST), `OrderItemViewSet` (ReadOnlyModelViewSet → list+retrieve only, BOLA-gated), `CouponViewSet`, `PaymentViewSet` (ReadOnlyModelViewSet), `WalletTransactionViewSet` (ReadOnlyModelViewSet), `AdminLogViewSet` (ModelViewSet, admin-only), `VendorSalesViewSet` (ReadOnlyModelViewSet, seller/admin), special endpoints `orders/create-razorpay-order/`, `orders/verify-razorpay-payment/`, `orders/{id}/invoice/`, gift-card `purchase/verify/check/redeem/list`, and `razorpay_webhook`.
- `api/purchase_requests.py` — canonical term fingerprinting (merchandise: sorted items + normalized address/contact + `use_wallet` boolean; gift: exact minor-unit amount).
- `api/settlement.py` — `create_provider_order()` (Razorpay I/O outside locks, amount/currency verified, UUID receipt), `validate_capture()`, `claim_capture()`, `validate_wallet()`, `record_gateway_capture()` (atomic intent→settled, order→paid, cart clear), `settle_gift_capture()`, `gift_response()` (inline base64 QR, never Cloudinary).
- `api/refunds.py` — `validate_refund_entity()`, `fetch_refund_payment()` (independent provider fetch outside locks), `record_processed_refund()` (global refund-ID dedup, cumulative accounting, full-vs-partial classification, `reverse_unfulfilled_order()` once).
- `api/fulfillment.py` — `fulfill_order()` (locks order then items ascending; verified-settlement gate; rejects delivered→shipped).
- `api/permissions.py` — `IsOwnerOrReadOnly`, `IsAdminOrOwner`, `IsOwnerOrAdmin`, `IsAdminUser` (custom role-based), `IsSellerOrAdmin`, `IsSellerAdminOrReadOnly`, `IsProductOwnerOrAdmin`, `IsAdminUserOrReadOnly`.
- `api/authenticate.py` — `CustomCookieAuthentication` (cookie primary, CSRF enforced on ambient-cookie auth, bearer fallback) + `enforce_csrf` (runs Django's complete token/Origin/Referer validation on every unsafe request, including anonymous).
- `api/utils/idempotency.py` — `get_idempotency_key` (header or body), 30s cache lock, 300s cached result, `store_idempotency_result`, `release_idempotency_lock`.
- `api/utils/async_tasks.py` — connection-managed `ThreadPoolExecutor` (max 10 workers, `close_old_connections` before/after; sync fallback in tests).
- `api/utils/pdf_generator.py` — ReportLab invoice generation.
- `api/email_service.py` — Anymail/Brevo email bridge (async via `run_async`); `send_welcome_email`, `send_order_email`, `async_notify_cancellation`, `send_vendor_new_order_email`, `async_notify_vendors`.
- `api/urls.py` — router at `/api/` (public), `secure/api/` router (admin panel), standalone auth/reset/webhook/invoice routes.
- `api/admin.py` — `UserAdmin` (role-gated readonly fields, protected-user deletion guard), `CommerceRecordAdmin` (read-only for Order/OrderItem/Payment/GiftCard/etc.), admin actions `ship_orders`/`deliver_orders` gated on `fulfill` permission.
- `ecommerce_platform/settings.py` — fail-closed `ALLOWED_HOSTS`/`CORS_ALLOWED_ORIGINS`/`CSRF_TRUSTED_ORIGINS`, cookie policy (`AUTH_COOKIE_SAMESITE` Lax/Strict/None, `AUTH_COOKIE_SECURE`), `TEST_RUNNER = IsolatedPostgresRunner`, database config via `database_config()`.
- `ecommerce_platform/database.py` — enforces postgres scheme + loopback + identity `eazyshop_dev`/`eazyshop_test`.
- `ecommerce_platform/environment.py` — `EAZYSHOP_RUNTIME` selector (local fails closed on missing `.env.local`; production requires `EAZYSHOP_ENV_FILE` or env-only).
- `ecommerce_platform/test_runner.py` — `IsolatedPostgresRunner`: single process, advisory lock 47004, non-superuser role check, network+DNS egress guard (only localhost Postgres port reachable).
- `api/throttles.py` — `AuthRateThrottle` (IP-scope, auth endpoints), `CheckoutRateThrottle` (User-scope, 30/minute prod).

**Backend tests** — `api/tests.py` (81 baseline + 48 new named tests; e.g. `test_04c_customer_cannot_delete_self`, `test_29_order_cancellation_restores_stock`, `test_fin09_stock_starvation`), `api/test_purchase_intents.py` (intent/capture/refund/concurrency/migration tests), `api/test_fulfillment.py` (fulfillment lock tests), `api/test_payment_privacy.py` (payment scoping), `api/test_cookie_auth.py` (cookie/CSRF journeys), `api/test_purchase_request_terms.py`, `api/test_payment_attempts_refunds.py`, `api/purchase_test_utils.py` (trusted-intent fixtures; **never imported by application code**), `api/test_environment.py`, `api/test_postgresql.py`, `api/test_fulfillment.py`, `api/purchase_reconciliation_report` management command.

**Frontend** — `App.js` (lazy routes: Home, Products, ProductDetails, Cart, Checkout, GiftCards, Login, Register, Dashboard, AdminPanel, Wishlist, OrderSuccess, VendorDashboard, ForgotPassword, NotFound), `AuthContext.js` (cookie session, `refreshUser` hydration, silent refresh queue, BroadcastChannel `eazyshop_wallet_sync`, tempCart sync), `utils/axios.js` (CSRF bootstrap, single masked token, origin check), `utils/loadRazorpay.js` (dynamic SDK script), `pages/*` (20), `components/*`, test suites; `frontend/build/` and `frontend/node_modules/` are build artifacts (not to be touched).

**Config & data** — `.env.local` (dev profile: `postgresql://eazyshop_dev:...@127.0.0.1:5434/eazyshop_dev`; **dev-level passwords present — never reused**), `.env.test` (`eazyshop_test` identity, `DEBUG=False`), `.env.postgres` (bootstrap), `.env.*.example` files (placeholders only), `compose.yaml` (Postgres 18.6-bookworm pinned @ digest, named volume `postgres_data`, init.sql mounted read-only), `docker/postgres/init.sql` (dedicated non-superuser `eazyshop_dev`/`eazyshop_test` roles, `REVOKE ALL ON DATABASE ... FROM PUBLIC`, schema ownership), `scripts/setup_local_db.py` (creates mode-0600 credential files; **refuses to overwrite existing ones** and backs up `db.sqlite3` first), `requirements.txt` (Django 5.2, DRF 3.16, SimpleJWT 5.5 + token blacklist, razorpay 2.0.1, dj-database-url 3.1.2, django-redis, django-filter, anymail, reportlab, pytest 9.1.1, Locust), `build.sh`, `manage.py`, `README.md` (v1.8.0 inventory), `docs/local-postgresql.md`, `docs/browser-auth.md`, `docs/purchase-settlement.md`.

**Deliverables** — `AUDIT_REPORT.md` (1,384 lines, 59 FIN/ARCH/SEC/FE findings), `REMEDIATION_PLAYBOOK.md` (Phase A–D + 30-60-90), `TEST_MATRIX.md`, `VERIFICATION_REPORT.md` (51 verified true / 5 partial / 3 false vs live code), `ORIGINAL_REQUEST.md`, `PROJECT.md`.

> **Credential hygiene:** `.env.local`, `.env.test`, `.env.postgres` are untracked mode-0600 files with real dev-level passwords (e.g. `EAZYSHOP_DEV_PASSWORD`). A separate B2B demo deployment **must** use freshly generated credentials for a distinct database and role (new port, new `.env.b2b-demo.*` files). These values are intentionally omitted from this document and are never printed by `setup_local_db.py`. `db.sqlite3` is a stale SQLite snapshot; the authoritative runtime is PostgreSQL, and `ecommerce_platform/test_runner.py` rejects any non-Postgres target.

### 1.3 Authoritative DRF endpoint derivation (the corrected contract basis)
Every `ViewSet` derives its actions from its mixin base (verified against DRF 3.16 site-packages):

| ViewSet | Mixin base | Exposed actions (HTTP) | Notes from source |
|---|---|---|---|
| `UserViewSet` | GenericViewSet + no default mixins | **create, list, retrieve, update, partial_update** (no destroy as a mixin action) | destroy overridden to admin-only; `request-otp` POST action; `verify-password` POST action |
| `AddressViewSet` | ModelViewSet | create, retrieve, list, update, partial_update, destroy | tenant-scoped; `perform_create` sets first-address-as-default |
| `CategoryViewSet` | ModelViewSet + `IsAdminUserOrReadOnly` | **all six** (read also AllowAny) | read cached 1h; write admin-only |
| `ProductViewSet` | ModelViewSet + `IsProductOwnerOrAdmin` | **all six** | write = product owner (admin/seller) or admin; `approve` action = admin-only POST; read: public sees approved+active |
| `ReviewViewSet` | ModelViewSet | all six | write one per user·product; seller sees own-vendor reviews |
| `WishlistViewSet` | ModelViewSet | all six | tenant-scoped |
| `CartViewSet` | ModelViewSet | all six | tenant-scoped |
| `CartItemViewSet` | ModelViewSet | all six | quantity ≤ current stock in `validate()` |
| `OrderViewSet` | List + Retrieve + Update | **create, list, retrieve, update, partial_update** | **destroy NOT exposed**. `admin-all` GET (admin-only). `cancel` POST (owner or `can_manage_orders`). `update()` rejects `order_items`; status-only PATCH/PUT allowed for staff; non-status data → `super().update()` |
| `OrderItemViewSet` | ReadOnlyModelViewSet | **list, retrieve** only | BOLA-scoped queryset (admin/all, seller own-line-or-buyer, customer own-order) |
| `CouponViewSet` | ModelViewSet + `IsAdminUser` | all six, admin-only | |
| `PaymentViewSet` | ReadOnlyModelViewSet | **list, retrieve** only | owner-only, or admin/staff full |
| `WalletTransactionViewSet` | ReadOnlyModelViewSet | **list, retrieve** only | owner-only, or admin full |
| `AdminLogViewSet` | ModelViewSet + `IsAdminUser` | all six, admin-only | |
| `VendorSalesViewSet` | ReadOnlyModelViewSet + `IsSellerOrAdmin` | **list, retrieve** only, seller/admin | `update_status` PATCH action on items (vendor ships, admin only delivers) |

**Special (non-router) endpoints** — `POST register/`, `GET csrf/`, `POST token/`, `POST token/refresh/`, `POST logout/`, `POST password-reset/request/`, `POST password-reset/verify/`, `POST password-reset/confirm/`, `POST/GET webhooks/razorpay/`, `GET orders/{id}/invoice/`, `POST orders/create-razorpay-order/`, `POST orders/verify-razorpay-payment/`, `POST gift-cards/purchase/`, `GET gift-cards/`, `POST gift-cards/verify/`, `POST gift-cards/check/`, `POST gift-cards/redeem/`.

This table **corrects** my first draft, which wrongly asserted `OrderViewSet` had only list/retrieve/update and that fulfillment was admin-action-only. Both are more permissive in the actual code — and therefore the B2B staff scope must be **explicitly** re-implemented at the new `/api/staff/` surface; it cannot be assumed from the existing routes.

---

## 2. TRANSACTION TRANSITION MAPPING (PRESERVED INVARIANTS — VERIFIED)

### 2.1 Checkout `POST orders/create-razorpay-order/` (views.py ~804–1009)
1. Input validation: list of `{product: int, quantity: int}`; duplicate quantities aggregated; non-positive quantities rejected.
2. `merchandise_terms(data, quantities)` builds canonical terms; `request_fingerprint()` = SHA-256 of JSON(sorted items, normalized address/contact, `use_wallet` bool). Gift terms = `{amount_minor}`.
3. Idempotency lock: 30s cache lock + 300s cached result keyed by `idem_{endpoint}_{user}_{sha256(key[:256])}`; key ≤128 chars; released on early error exits.
4. **Lock order: user → products (ascending PK).** Server prices recomputed from Product rows. Rejected: inactive product, `approval_status != approved`, insufficient `stock < qty`, product not found, non-positive total.
5. **Atomic stock reservation:** `product.stock -= qty; product.save(update_fields=['stock'])` inside the `transaction.atomic()`. **This is the only stock mutation path in the current codebase; there is no separate reservation table.**
6. Create `Order` (status `pending_payment`, `total_price` = server-recomputed — **client-supplied `total_price`/`price` are discarded**), `OrderItem`s (10% platform fee / 90% seller earnings computed from server price), wallet `Payment` rows only for the wallet portion (status `completed`, `verified_at` set).
7. Create `PurchaseIntent` (state `pending`, `expected_amount` = remaining gateway leg, `wallet_amount` = deducted, `request_fingerprint` recorded).
8. **Locks released; then** `create_provider_order()` outside locks (Razorpay `client.order.create` with `payment_capture=1`, 5s timeout). Response amount/currency/receipt verified; only then is `provider_order_id` bound in a second short transaction (also binds `gateway_order_id` on the order).
9. Branch: `use_wallet && wallet_balance >= server_total` → full wallet coverage: `record_wallet_transaction(...'DEBIT_ORDER')`, Payment `completed`+`verified_at`, intent `settled`, order→`processing`, cart cleared, status email. Otherwise return checkout identifiers (`intent_id`, `order_id`, `razorpay_order_id`, `amount`, `currency`, `key_id`).
10. Idempotent retries: pending intent → same identifiers; settled intent → existing order; identical-fingerprint retry → **replay of the original outcome** (never a second provider order); different-fingerprint retry → **409 `purchase_request_conflict`**; creating/unknown outcome → **409** without a second provider request.

**Invariant (verifiable at line 888–896):** stock is reserved **before** any provider call, and the client's `total_price`/`price` are never used to compute anything.

### 2.2 Payment verification `POST orders/verify-razorpay-payment/` (~1011–1090)
- **Order scoped to the caller before any query or provider call:** `Order.objects.select_for_update().filter(pk=order_id, user=request.user).first()`.
- Schema validation of `order_id`/`payment_id`/`gateway_order_id` (types, lengths, ASCII/digit).
- Signature check via `client.utility.verify_payment_signature` (order id, payment id, signature).
- `payment.fetch(payment_id, timeout=5)` and `validate_capture()`: ID matches, `order_id` == intent's `provider_order_id`, `status == 'captured'`, currency INR, `amount` == intent expected (integer minor units), `amount_refunded == 0`, method not `wallet`.
- `record_gateway_capture()`: create/update Payment (`transaction_id`, `payment_method` = gateway method, `amount`, `verified_at`); if the order was already cancelled the payment is set `refund_pending` (late capture) and one refund attempt runs outside locks; otherwise intent→`settled`, order→`paid`, cart cleared. Duplicate capture returns the existing payment (idempotent).
- **Invariant:** the signature binds the provider order and payment IDs; the fetched **amount comes from the gateway**, never the client.

### 2.3 Webhook settlement `webhooks/razorpay/`
- Verify signature; store body-hash fingerprint in `ProviderEvent` (dedup PK, state `received`) **before** any financial mutation; revalidate durable state on every delivery (never shortcut on inbox state).
- `payment.captured` / `order.paid` → `_process_merchandise_event()`: order lookup by `gateway_order_id`, locks user + intent, `validate_wallet()` then `record_gateway_capture()`. Late capture on an already-cancelled order triggers one refund attempt.
- `refund.processed` → `record_processed_refund()` (separate accounting path).
- `payment.authorized` / `payment.failed` → observed in `ProviderEvent` only; **do not** close the purchase, release stock, or refund the wallet.

### 2.4 Fulfillment (`api/fulfillment.py`; `Order.update` lines 611–640; `OrderItem.save` lines 280–325)
- Transitions: `pending → pending_payment → paid → processing → shipped → delivered`; cancellable while `pending`/`pending_payment`/`paid`/`processing`.
- `fulfill_order(order_id, status, *, item_id=None, vendor_id=None)`: `select_for_update()` on order, then items ordered by PK; `require_verified_settlement()` gate; `delivered → shipped` rejected; per-line status advance inside `OrderItem.save()`, which validates `order.status in ('paid','processing','shipped')` and the item transition map `{'pending':'shipped','shipped':'delivered'}`.
- Auto-advance: order→`shipped` when all active items ship; order→`delivered` when all non-cancelled items are delivered.
- Admin `delivered` (VendorSalesViewSet `update_status`) is admin-only; vendor `shipped` allowed.

### 2.5 Cancellation `OrderViewSet.cancel` (lines 668–799)
- Lock order → user → products (ascending); verify `PurchaseIntent` exists; reject if `ProviderPaymentClaim.refunds` already exist or intent is terminal (`cancelled`/`failed`/`refunded`/`reconciliation`); `validate_wallet()`.
- Order→`cancelled`; active items→`cancelled`; stock restored once per live line; wallet legs reversed (`REFUND_ORDER`, amount matched to the original `DEBIT_ORDER` ledger); gateway payments staged `refund_pending` (claim→`refund_pending`), then one Razorpay refund attempt per payment **outside the lock**.
- **No model-level guard against a second HTTP cancellation** — the frontend uses `isSubmittingRef` to prevent double-click. Idempotency on the cancellation endpoint itself is **not** implemented; the contract below proposes adding it.

### 2.6 Refunds (server-side, provider-driven; `api/refunds.py`)
- The design has **no customer partial-refund button**; refunds enter via (a) cancellation staging + Razorpay refund API + signed `refund.processed` webhook, or (b) a full captured amount arriving via webhook.
- `record_processed_refund()`: append-only. `ProviderPaymentClaim.get_or_create` with ID arbitration; `ProviderRefund.get_or_create` dedup on `refund_id`; cumulative accounting (`Sum(refunds.amount)` vs `max(provider_cumulative)`); reject if evidence sum exceeds claim amount; `claim.state = refunded` + `intent.state = refunded` + local Payment `refunded` **only when full**; partial → `refund_pending`/`reconciliation`.
- Full refund → `reverse_unfulfilled_order()`: cancel order, cancel active items, restock once per line, wallet return once. **Partial refunds freeze fulfillment and redemption; shipped/delivered orders need a manual returns decision (no auto-restock).** No automatic reservation-expiry job exists (explicitly stated in `purchase-settlement.md`).

### 2.7 Gift cards (purchase → mint → redeem; views.py ~1656–1802; settlement.py ~141–167)
- `POST gift-cards/purchase/`: amount validated (positive, ≤ 99,999,999.99, exactly two decimals, `amount*100` integral), fingerprinted, intent created (pending), provider order created.
- `POST gift-cards/verify/`: scope to purchaser intent; verify signature + fetched payment; `settle_gift_capture()` mints `GiftCard(owner=None, initial=current=amount)` + ISSUE transaction atomically; intent→`settled`.
- `POST gift-cards/redeem/`: intent `settled` + claim captured → lock intent & card; `current_balance*100 == intent.expected_amount` verified; if balance > 0: `CREDIT_GIFT_CARD` ledger entry to user wallet, owner set, balance→0, `is_active=False`, REDEEM transaction. **One-time redemption**; expired card rejected; spent-value recovery after refund → `reconciliation` (no second credit).
- QR image returned inline as `data:image/png;base64,...` — **never** written to Cloudinary.

### 2.8 Concurrency / idempotency surfaces (verified)
- Checkout conflict: same key + different fingerprint → 409 (`purchase_request_conflict`, returned **before** provider calls or financial mutation); same key + identical fingerprint → replay of the original outcome.
- Registered regression cases: concurrent same-key creation (one provider order), concurrent cross-purpose global claim arbitration, concurrent duplicate item shipment (one line changes once), browser/webhook race finalizing each purpose once, duplicate/partial refund evidence accumulation, concurrent checkout for the last in-stock item (FIN-09: exactly one order, stock→0).
- Test posture: `IsolatedPostgresRunner` enforces one process, `eazyshop_test` identity, advisory lock 47004, non-superuser role, network+DNS egress guard to anything except the local Postgres port.

### 2.9 Auth/security (preserved)
- HTTP-only JWT cookies (`access` 10 min, `refresh` 7 days) with dynamic SameSite/Secure; CSRF enforced on every unsafe request including anonymous cookie sets; Origin/HTTPS Referer validation via `enforce_csrf`.
- Dual-mode: cookie primary; explicit bearer supported for non-browser clients; **an ambient access cookie still requires CSRF even when a bearer header is present** (`authenticate.py` lines 25–29).
- Silent refresh queue (one active refresh at a time, queuing waiters); cross-tab `BroadcastChannel` (`eazyshop_wallet_sync`) for wallet balance sync; server-side `refreshUser` hydration.
- CORS/CSRF origins are exact HTTPS lists; production requires `EAZYSHOP_RUNTIME=production` + `EAZYSHOP_ENV_FILE` (env-only also supported); local mode is fail-closed on missing/invalid `.env.local`.

---

## 3. RETIREMENT VS REUSE (UPDATED, MARKETPLACE-TO-ONE-BUSINESS)

### 3.1 Reuse verbatim (hardened; test-covered)
| Component | Transfer path | Source |
|---|---|---|
| Identity: register/login/refresh/logout/OTP password reset | Generic customer identity; role gate only | `RegisterView`, `CookieTokenObtainPairView`, `CookieTokenRefreshView`, `LogoutView`, `VerifyOTPView`, `RequestPasswordResetView`, `ConfirmPasswordResetView`, `CustomCookieAuthentication` |
| Cart system | Tenant-scoped, generic | `CartViewSet`, `CartItemViewSet` (+ `Cart/CartItem` models) |
| Catalog read path | `ProductViewSet.get_queryset` returns approved+active; B2B re-wires the *authorization* to a single authorized catalog | `ProductViewSet`, `ProductSerializer` |
| Checkout purchase engine | **Most critical invariant** (pricing, reservation, intent, settlement) | `create_razorpay_order`, `verify_razorpay_payment`, `PurchaseIntent`, `settlement.py`, `refunds.py`, `fulfillment.py` |
| Razorpay settlement | Gateway-agnostic in structure | `settlement.py`, `webhooks/razorpay/` |
| Wallet split-payment | Optional for B2B ("credit account"); keep primitives | `validate_wallet()`, `record_wallet_transaction()` |
| Refund evidence ledger | Refunds remain server-side operator actions | `refunds.py`, `ProviderRefund` |
| Fulfillment state machine | Generic order→ship→deliver; extends with inbound | `fulfillment.py`, `Order`/`OrderItem` statuses |
| AdminLog + Django admin read-only commerce guards | Staff audit trail; operator safety | `AdminLogViewSet`, `CommerceRecordAdmin`, `UserAdmin` guards |
| PDF invoice generation | Reuse for B2B tax invoices | `pdf_generator.py` |
| Idempotency, throttles, async task pool | Generic infra | `idempotency.py`, `throttles.py`, `async_tasks.py` |
| Test harness + network egress guard | Isolated regression isolation | `test_runner.py`, `test_environment.py`, `test_postgresql.py` |
| Frontend shell: axios CSRF client, Razorpay loader, error boundary, server-wakeup, toast | Generic shell | `utils/axios.js`, `loadRazorpay.js`, `ErrorBoundary`, `ServerWakeup`, `AppToaster` |

### 3.2 Retirement (multi-vendor primitives with no B2B meaning)
| Retire | Location | Replacement / note |
|---|---|---|
| `Product.vendor` FK + approval pipeline | `Product` model; `ProductViewSet.perform_create` (auto `pending` for non-admin); `approve` action; `ProductAdmin`; `get_queryset` approved-only filter | Single business: products owned by the store; approval → always live (or dropped). **Corrects v1:** do not simply keep `vendor` — the approval path is seller governance and must be removed from the storefront's read path. |
| 10/90 platform fee / seller earnings split | `OrderItem.platform_fee`, `seller_earnings`, `fulfill_order` vendor routing | B2B revenue = 100% platform. Fields deprecated for historical reads (never delete) or removed. |
| Seller / vendor role + seller-gated views | `User.ROLE_CHOICES`, `VendorSalesViewSet`, `VendorDashboard`, `IsSellerOrAdmin`, `IsSellerAdminOrReadOnly`, `IsProductOwnerOrAdmin` | No seller view in a one-business store; fulfillment becomes staff-only. |
| Reviews / Wishlist | `Review`, `Wishlist`, `ReviewViewSet`, `WishlistViewSet` | Optional B2B add-on; not core wholesale. |
| Coupon/promo engine | `Coupon` | Optional B2B add-on; retail coupons don't map to wholesale. |
| Gift card purchase/redemption | `GiftCard` + purchase flows | **Not** a core wholesale primitive. It IS a mature mint/redemption/refund engine that could double as a staff "issue credit" channel — but it must not be reachable from the customer storefront. |
| Guest / temp cart + localStorage fallback | `Home`, `ProductDetails`, `Products` guest branches, `tempCart` | B2B is staff-logged-in only; no guest checkout. |
| `/admin/secure/api/` admin router | `urls.py:63` | Rename/wrap for staff-only; underlying role gates remain. |

### 3.3 New B2B-only surface (staff-only; never customer-facing)
1. **Wholesale catalog:** staff create/edit products, set price tiers + min-qty rules; catalog read resolved to the applicable tier price.
2. **Manual outbound sales:** staff receive customer demand (phone/email/portal) and create a sales order with explicit payment state — **without fabricating a gateway settlement.**
3. **Inbound procurement:** supplier master, purchase orders (draft→issued→partially received→received→closed), goods receipts (line-level `received_quantity`, partial receipts).
4. **Replenishment drafts:** reorder planning → convert to PO.
5. **Outbound fulfillment:** reconcile with the existing `Order`/`OrderItem` transition model (see §5.4); split shipments supported.
6. **B2B customer accounts:** credit limit, payment terms, tax ID, price-tier assignment — stored against `User`.
7. **Staff RBAC:** per-operation scopes on the new `staff` surface (see §6.2).

---

## 4. DATA MODEL: AUTHENTICATED INVENTORY PATH, PROCUREMENT, FULFILLMENT

### 4.1 The authoritative inventory mutation path (single source of truth)
The existing codebase has **no inventory ledger**: `Product.stock` is mutated directly in several places (`product.save()` after checkout reservation; stock restocked in cancellation and refund paths; cart `validate()` reads it). For a wholesale business the correct design is an **append-only ledger plus a derived balance**.

**Corrected cardinality (fixes v1's ambiguous wording):**
| Table | Primary key | Cardinality / FK notes |
|---|---|---|
| `warehouse` | `id` | One warehouse for the demo (the business is single-location); extensible to many. |
| `product_warehouse_stock` | (`product_id`, `warehouse_id`) | **One row per (product, warehouse)** — this is the current balance projection: `available_qty = book_qty − reserved_qty`. Check `available_qty >= 0`. |
| `inventory_ledger` | `id` (serial/UUID) | Append-only row for **every** stock delta: `product_id`, `warehouse_id`, `reference_type` (`CHECKOUT_RESERVE`/`CHECKOUT_COMMIT`/`CHECKOUT_RELEASE`/`RECEIPT_IN`/`RECEIPT_ADJUST`/`MANUAL_ADJUST`/`FULFILL_OUT`/`FULFILL_RETURN`/`ORDER_CREATE`/`ORDER_CANCEL_RELEASE`), `reference_id`, `quantity_delta` (+inbound, −outbound), `running_balance` **after** the delta, `created_by` (staff user), `created_at`. **Every mutating endpoint must write one ledger row inside the same transaction that updates the balance.** |
| `stock_reservation` | `id` | Per-order or per-line reservation: `order_id`+`order_item_id`, `product_id`, `warehouse_id`, `quantity`, `status` (`open`/`committed`/`released`), `created_at`, `expires_at`. **Released in the same transaction that decrements `product_warehouse_stock.available_qty` (checkout commit) or restores it (cancellation/release).** |

**Invariant (assertable, testable):** `product_warehouse_stock.available_qty = SUM(inventory_ledger.quantity_delta WHERE reference_type IN inbound∪outbound) − SUM(stock_reservation.quantity WHERE status=open)`. The ledger is the **audit** trail; the reservation table is the **projection** of open sales; `available_qty` is what procurement and replenishment read. **No endpoint writes `Product.stock` directly.** The legacy checkout (`create_razorpay_order`) currently writes `Product.stock` — for the B2B demo it should be migrated to ledger+reservation-first, or kept as a legacy path behind a feature flag with the invariant verified against it. **Corrects v1:** there is no existing `stock_reservation` table; it is proposed here, and the existing stock decrement must be replaced, not coexist unbridled, in the B2B code path.

### 4.2 Procurement models (corrected 1:N cardinality vs v1)
| Table | PK | Cardinality notes |
|---|---|---|
| `supplier` | `id` | Master: name, contact, tax_id, lead_time_days. **1:N to `purchase_order`** — one row. |
| `purchase_order` | `po_number` (string) or `id` | `supplier_id` FK, `status` ∈ {draft, issued, partially_received, received, closed, cancelled}, `created_by` (staff), `created_at`, `expected_date`. **1:N to `purchase_order_line`** — **one PO can have many lines** (this corrects v1's implicit suggestion). |
| `purchase_order_line` | `id` | `po_id` FK, `product_id` FK, `ordered_qty`, `received_qty` (computed `SUM(goods_receipt_line.received_qty)` or maintained per-line), `unit_cost`, `status` ∈ {pending, received, cancelled}. **N:1 to supplier via PO; 1:1 to product.** |
| `goods_receipt` | `gr_number` (string) or `id` | `po_id` FK (nullable if ad-hoc inbound), `status` ∈ {draft, posted}, `receipt_date`, `created_by`, `created_at`. **1:N to `goods_receipt_line`.** |
| `goods_receipt_line` | `id` | `gr_id` FK, `po_line_id` FK (nullable), `product_id`, `received_qty`, `unit_cost`, `damage_qty`. **Every posted line writes one `inventory_ledger` row with delta `+received_qty` (−`damage_qty` if written off).** |

**Inbound state machine:** `purchase_order`: draft → issued (→ cancellable) → partially_received / received → closed. `purchase_order_line`: pending → received (partial receipt allowed; `received_qty ≤ ordered_qty` enforced by a CheckConstraint; over-receipt is a new ad-hoc `RECEIPT_ADJUST` ledger entry, not a direct PO line update). `goods_receipt`: draft → posted (immutable; adjustments go through a new receipt/adjustment ledger row).

### 4.3 Outbound fulfillment reconciled with existing Order/OrderItem
**Do not introduce a separate `Shipment` as a competing state machine.** The existing `OrderItem.status ∈ {pending, shipped, delivered, cancelled}` is the authoritative fulfillment state; an order advances when its lines advance. **Correct approach:** add an optional `shipment` aggregate **only for packing/tracking**, leaving `OrderItem.status` untouched:

| Table | PK | Notes |
|---|---|---|
| `shipment` | `id` | `order_id` FK, `status` ∈ {draft, picked, shipped, delivered}, `tracking_number` (nullable), `created_by`, `created_at`. |
| `shipment_line` | `id` | `shipment_id` FK, `order_item_id` FK (1:1 mapping), `quantity`. |

**Rules:** a shipment is a **log** of fulfillment, not its trigger. The order/item status still advances through the existing `fulfill_order()` gate (verified settlement, transition matrix). When all lines of an order ship → order→`shipped`; when all non-cancelled lines are delivered → order→`delivered`. If split shipments are needed in the demo, the `shipment` aggregate records per-line quantities shipped; the single `OrderItem.status` still reflects the last state. **Corrects v1:** the `shipment` model is optional and subordinate to the existing transitions, not a replacement.

### 4.4 Wholesale pricing & B2B customers
| Table | PK | Notes |
|---|---|---|
| `price_tier` | `id` | `name` (e.g. Silver/Gold/Platinum). |
| `wholesale_price` | (`product_id`, `tier_id`) | `unit_price`, `min_qty`, `valid_from`, `valid_to`. **Checkout resolves tier price over `Product.price`; `Product.price` becomes the RRP/list reference.** |
| `b2b_customer_profile` | `user_id` (FK→User, PK) | `company_name`, `tax_id`, `credit_limit`, `payment_terms_days`, `price_tier_id` FK. **One row per customer (the `User` record is still the auth principal; no new auth table).** |

### 4.5 Staff device table (server-side only; see §6.2)
| Table | PK | Notes |
|---|---|---|
| `staff_device` | `id` | `identifier` (hardware/keyring-derived; unique), `name`, `created_by` (admin), `created_at`, `last_seen_at`, `is_active`. |
| `staff_session` (optional; **deferred until STOQIFY needs it**) | — | If the desktop needs server-side refresh/revocation, a compact session table keyed by `session_id` with `device_id` and `revoked_at`. **Not required if the desktop relies solely on signed JWTs.** |

---

## 5. EXISTING INVARIANTS TO PRESERVE (VERIFIED AGAINST SOURCE)

The B2B contract **must not weaken** any of the following (each cited to source):

1. **Server-authoritative pricing:** `create_razorpay_order` recomputes `total_price` from locked Product rows; client `total_price`/`price` discarded (views.py ~875–906).
2. **Pessimistic lock order:** user → order → intent → products (ascending PK) → order_items. Reused verbatim in cancellation (user → products ascending, lines processed after restock) and webhook late-capture (order → user → intent).
3. **Atomic stock reservation before provider call** (views.py ~888–896); rollback on early failure releases the lock (no orphaned reservation in the current checkout — the reservation is a direct stock decrement, not a table row).
4. **Intent immutability:** `PurchaseIntent.save()` freezes purpose, purchaser, order, currency, expected/wallet amounts, wallet debit, idempotency key, fingerprint; closed intents cannot be reactivated.
5. **Global claim PK arbitration:** `ProviderPaymentClaim.payment_id` is a global PK across purposes; concurrent claims arbitrate on `get_or_create`; duplicate intent binding rejected.
6. **Refund fullness gate:** only a **complete itemized cumulative** refund (`ProviderRefund` sum == claim amount AND provider cumulative == claim amount) can reverse an unfulfilled purchase; partials freeze (`refund_pending`/`reconciliation`) and block fulfillment/redemption.
7. **Wallet ledger evidence:** `validate_wallet()` requires the debit to exist with matching type/amount/reference; refund reverses only the original `DEBIT_ORDER` ledger entry.
8. **Payment ownership scope:** customer `verify` scopes the order to `user` before any provider call; admin visibility grants no right to verify another buyer's purchase (PaymentPrivacyTests).
9. **Last-admin guard:** `UserViewSet.destroy` blocks reducing admin/staff/superuser count to zero; protected if FK'd by orders.
10. **Django admin commerce read-only:** `CommerceRecordAdmin` blocks add/change/delete on Order/OrderItem/Payment/GiftCard/*intent* tables.
11. **Test isolation:** `IsolatedPostgresRunner` posture (single process, advisory lock, non-superuser, egress guard) must continue to hold for the B2B demo's test DB.
12. **No automatic reservation expiry / no background reconciliation worker** (stated in `purchase-settlement.md`): a staff-owned aging alert is a **P2/opt-in**, not part of the P0 contract.

---

## 6. STOQIFY INTEGRATION CONTRACT (BACKEND SIDE — DERIVED, NOT ASSUMED)

### 6.1 Assumptions explicitly stated
- STOQIFY lives in a **separate Tauri v2 repository** not present here. Every desktop-side assertion below is **proposed** and must be validated by STOQIFY engineers before implementation.
- The desktop is **online-only** unless STOQIFY's repo shows an embedded offline cache. If offline caching exists, §6.6 sync rules must be renegotiated.
- The desktop's **only** business-logic dependency on EazyShop is the staff API surface defined here; the customer storefront is public.
- **No new authentication infrastructure is assumed.** The desktop can authenticate either (a) a staff JWT issued by the existing Django app — the recommended, zero-new-dependency path — or (b) a device-identity token if STOQIFY already ships a keyring-based identity. **Option (a) is the minimal, code-grounded path and is the default below.**

### 6.2 Staff authentication model (server-side, zero new infra)
**Principle:** privileged operations are never reachable through customer credentials.

1. **Staff token (JWT):** issued by the **existing** Django app at a staff login endpoint with claims `{ sub, role, scope, device_id, iat, exp }`. **Customer JWTs lack `device_id` and cannot be issued a staff scope.** This reuses `djangorestframework_simplejwt`; no new auth library.
2. **Device registration (migration 0029 + one admin action):** admin creates a `staff_device` row (`identifier` = desktop-provided hardware- or keyring-derived string, `name`, `created_by`, `is_active`). The identifier is **signed by the desktop at build/install time** (Tauri `signatures.json`-style attestation); the server stores it, never the private material.
3. **Layered gate on every `/api/staff/*` endpoint:**
   - Layer 1 — `StaffJWTAuthentication` (DRF authentication class): decode the Bearer token, verify it was issued by this tenant, extract `device_id`, verify the device exists and `is_active=True` in `staff_device`.
   - Layer 2 — per-endpoint `scope` permission (e.g. `ProcurementScope('procurement:write')`), evaluated as a **class-level `permission_classes`** on each staff view. Customer routes (`/api/`, `/api/gift-cards/*`, `/api/token/*`, `/api/webhooks/*`) never import or reference staff scopes.
4. **Staff role → scope map** (derived from what the existing marketplace grants today; the demo will demonstrate at least the first four):

| Staff role | Scopes | Analog in existing code |
|---|---|---|
| `fulfillment_agent` | `orders:read`, `orders:write` | `can_manage_orders()` on `OrderViewSet` |
| `procurement_agent` | `procurement:read`, `procurement:write` | (new; admin-only today) |
| `inventory_agent` | `inventory:read`, `inventory:write` | (new; `UserAdmin`/`ProductAdmin` edit today) |
| `finance_agent` | `finance:read`, `finance:write` | `can_view_all_orders()` + admin refunds today |
| `admin` | all scopes | `IsAdminUser` |

**Corrects v1:** the plan drops the earlier idea of a separate "Tauri token store" or `StaffDeviceToken` table. Authority flows from the server-issued JWT + the server-side `staff_device` registry; the desktop never holds a refresh secret that the server must track unless offline operation is required (deferred).

### 6.3 Staff API surface — endpoints **derived from actual DRF behavior**
Base path: `/api/staff/`. A parallel read-only mirror for public read (if the storefront needs the same catalog read) is **not** required for the demo; the demo storefront is Tauri-closed or uses the existing public read with B2B-only products.

| Endpoint | Method | Scope | Derived from / comment |
|---|---|---|---|
| `/staff/auth/login/` | POST | none (trusted network / mTLS) | Exchanges staff credentials + `device_id` for signed JWT. **Corrects v1:** this is a *new* endpoint, not derived from DRF CRUD — DRF `TokenObtainPairView` is reusable as the base. |
| `/staff/auth/refresh/` | POST | none | Reuse `CookieTokenRefreshView` logic (rotation + blacklist). |
| `/staff/auth/logout/` | POST | staff | Blacklist + set `staff_device.last_seen_at`. |
| `/staff/catalog/products/` | GET, POST | `products:write` | **Corrects v1:** `GET` requires no write scope (public-read analogue: `products:read`), `POST` needs `products:write`. ModelViewSet → list+create. Pagination: DRF `PageNumberPagination` (`page_size=25`, `max=100`). |
| `/staff/catalog/products/{id}/` | GET, PATCH, PUT, DELETE | GET: `products:read`; PATCH/PUT/DELETE: `products:write` | ReadOnlyModelViewSet-style split: read action separated from writes — **do not** expose PUT/DELETE unless the demo needs product deletion. **Corrects v1:** I previously listed PUT/DELETE; the precise derivation is that the read action may be read-scope while the four write actions require write scope. |
| `/staff/catalog/categories/` | GET, POST | `categories:read` / `products:write` | |
| `/staff/catalog/wholesale-prices/` | GET, POST, PATCH, PUT, DELETE | `pricing:read` / `pricing:write` | New resource; ModelViewSet. DELETE cascades on `wholesale_price` only (no FK from order items at checkout time — price is captured on the OrderItem). |
| `/staff/catalog/wholesale-prices/{id}/` | GET, PATCH, PUT, DELETE | `pricing:read` / `pricing:write` | |
| `/staff/catalog/prices/resolve/` | POST | `orders:read` | Input: `{product_id, tier_id, qty}` → server resolves the applicable wholesale price vs list price (this is the pricing lookup, not an order). |
| `/staff/orders/` | GET, POST | GET: `orders:read`; POST: `orders:write` | **Manual outbound sales order** (see §7). |
| `/staff/orders/{id}/` | GET | `orders:read` | Detail: order + intent/claim/refund evidence + ledger projections (read-only). |
| `/staff/orders/{id}/cancel/` | POST | `orders:write` | Reuse `OrderViewSet.cancel` lock semantics; **no** Razorpay refund attempt — manual orders have no gateway leg. Returns 409 on duplicate key. **Corrects v1:** add idempotency-key support (not present in the original cancel). |
| `/staff/orders/{id}/fulfill/` | PATCH | `fulfillment:write` | Input `{status: shipped\|delivered}` → `fulfill_order()`; scope-gated. PATCH only (mirrors existing partial_update surface). |
| `/staff/orders/{id}/ship/` | POST | `fulfillment:write` | `fulfill_order(order_id, 'shipped')` — an explicit action path (mirrors the admin action pattern). |
| `/staff/orders/{id}/deliver/` | POST | `fulfillment:write` | `fulfill_order(order_id, 'delivered')`. |
| `/staff/orders/{id}/invoice/` | GET | `orders:read` | Reuse `DownloadInvoiceView` PDF generation (ReportLab). |
| `/staff/procurement/suppliers/` | GET, POST, PATCH, DELETE | `procurement:read` / `procurement:write` | Supplier master. |
| `/staff/procurement/purchase-orders/` | GET, POST, PATCH | GET/POST: `procurement:read`; PATCH on draft: `procurement:write` | List; create PO (draft); PATCH to issue → transitions draft→issued (only if all lines have products). |
| `/staff/procurement/purchase-orders/{id}/` | GET, DELETE | GET: `procurement:read`; DELETE (draft only): `procurement:write` | |
| `/staff/procurement/purchase-orders/{id}/issue/` | POST | `procurement:write` | `fulfill_order`-style action path: draft→issued. |
| `/staff/procurement/purchase-orders/{id}/receipt/` | POST | `procurement:write` | Input `{gr_number?, lines: [{product_id, received_qty, unit_cost, damage_qty?}]}` → create `GoodsReceipt`+`GoodsReceiptLine`, post → ledger `RECEIPT_IN` rows, update PO line `received_qty`, update PO status (partial→partially_received→received), **update `product_warehouse_stock` via the single authoritative path (ledger + balance update in one transaction).** |
| `/staff/procurement/goods-receipts/` | GET | `procurement:read` | |
| `/staff/procurement/replenishment/drafts/` | GET, POST | GET: `procurement:read`; POST: `procurement:write` | Low-stock report (computed from `warehouse_stock.available_qty`) → draft → convert to PO. |
| `/staff/inventory/stock/` | GET | `inventory:read` | `product_warehouse_stock` balances: `available_qty`, `book_qty`, `reserved_qty`; filter by product/category; low-stock threshold. |
| `/staff/inventory/ledger/` | GET | `inventory:read` | Filterable append-only ledger (`reference_type`, `reference_id`, `product_id`, `created_by`, `from`/`to`); **write never exposed.** |
| `/staff/inventory/adjustments/` | POST | `inventory:write` (dual-approval if \|delta\| > threshold) | Manual stock adjustment (`RECEIPT_ADJUST` ledger row); **Corrects v1:** adjustments are **new ledger rows**, never in-place balance edits. Threshold dual-approval = a second staff `finance:write` token must co-sign; recorded as `created_by` + `approved_by` on the ledger row. |
| `/staff/inventory/adjustments/{id}/approve/` | POST | `finance:write` | Dual-approval action path. |
| `/staff/inventory/reservations/` | GET, DELETE | GET: `orders:read`; DELETE: `orders:write` | List open reservations; release (cancels the order's intent/lock and restores stock via the ledger path). |
| `/staff/payments/` | GET | `orders:read` (+ `finance:read` for ledger view) | Order payments with intent/claim/refund evidence; customer payment IDs read-only. |
| `/staff/payments/manual/{order_id}/post/` | POST | `finance:write` | **Manual payment posting for a manual order:** mark Payment `completed` + intent settled via `record_internal_settlement()` (see §7) — **never fabricates a gateway capture; no provider I/O.** |
| `/staff/payments/{payment_id}/refund/` | POST | `finance:write` | Full refund of an eligible paid order: stage `refund_pending`, one Razorpay refund attempt (real keys in demo → mock; test keys in B2B profile), record `ProviderRefund` evidence. Mirrors cancellation refund path. |
| `/staff/reports/stock-reconciliation/` | GET | `inventory:read` | **Read-only**, count/summarize only — patterned on the existing `purchase_reconciliation_report` (no PII, no provider IDs). |
| `/staff/reports/settlement-status/` | GET | `finance:read` | Read-only reconciliation counts (`purchase_reconciliation_report` template). |

**Pagination & idempotency:** all list endpoints use DRF `PageNumberPagination` (`page_size=25`, `page_size_query_param`, `max_page_size=100`). Every write endpoint accepts an `Idempotency-Key` header (or body); duplicate key with identical payload → return cached 201/200 (not 409, per the existing `idempotency.py` contract which returns the cached result for any prior successful outcome). **Corrects v1:** I previously said "409 on duplicate key" — that was wrong. Per `idempotency.py`, a repeated key **replays the original outcome (200/201)**, while a *different* key with *conflicting* payload gives 409. This must be reflected in the demo acceptance criteria.

**Error model:** `{error, code}` with existing codes (`purchase_request_conflict`, `purchase_request_unverifiable`) plus new ones (`not_enough_stock`, `invalid_status_transition`, `staff_scope_required`, `device_not_registered`, `manual_order_no_gateway_leg`). **Corrects v1:** the 409 semantics above now match `idempotency.py` exactly.

**Transport & network:** HTTPS/TLS required; optional mTLS for on-prem Tauri→backend. The `webhooks/razorpay/` path remains signature-authenticated and unchanged.

### 6.4 What is NOT a staff endpoint (explicitly excluded)
- No customer-facing wholesale catalog route under `/staff/`; customers use the public storefront.
- No customer-accessible gift-card purchase/redemption under `/staff/`; gift cards remain a customer-facing flow (or an opt-in staff credit channel behind `promo:write`).
- No public exposure of `staff_device` rows or staff session secrets.
- No staff scope derivable from a customer JWT (verified by the Layer 1 gate).

### 6.5 [STOQIFY REPO NEEDED — P0 blocker for the desktop half, NOT the backend half]
The following cannot be finalized without inspecting STOQIFY's repository. **The backend contract in §6.3 stands as-is**; these are the exact questions to ask the STOQIFY team:
1. Tauri v2 version and IPC mechanism (`tauri::invoke` vs event channel vs WebSocket).
2. Secret/token storage: OS keyring abstraction? `zeroize`/`secrecy` usage? Hardware-key binding?
3. Whether the desktop needs a **server-side session table** (refresh/revocation) or relies solely on signed JWTs.
4. Offline-capable operation: embedded SQLite cache + conflict resolution? If yes, §6.6 rules apply.
5. Background-task support (reservation-expiry alerts, aging report scheduling) — **deferred** since the current contract has none.
6. Update/signing mechanism (`signatures.json`, Tauri updater) and how the demo binary is signed.
7. **Scope naming**: does STOQIFY define its own roles, or does it consume EazyShop scopes wholesale? **Critical:** EazyShop's backend defines the scopes above; if STOQIFY uses different names, the mapping table in §6.2 must be renegotiated — but the **existence and server-side nature** of the gates does not change.
8. Whether STOQIFY already implements any procurement/fulfillment logic (avoid dual-writes to EazyShop).
9. Network/proxy posture (NAT/proxy support) and whether the demo must run fully online.
10. Whether the desktop connects to EazyShop's PostgreSQL directly (unlikely) or via the API only (assumed).

### 6.6 [STOQIFY REPO NEEDED] Sync rules if offline mode is required
If STOQIFY ships an embedded cache:
- **EazyShop remains the single source of truth.** The desktop cache is a read-through/optimistic-write cache.
- Every staff write goes through the EazyShop `/api/staff/*` endpoint (no direct DB access).
- Optimistic updates validated on sync: inventory reads are cached with TTL ≤ 60s; reservations created on the desktop are validated against current `available_qty` by the server on commit.
- No two desktops may concurrently hold writable access to the same `purchase_order`; the desktop serializes via the server's `Idempotency-Key` contract.

---

## 7. MANUAL OUTBOUND SALES: CORRECTED FINANCIAL MODEL (NO FABRICATED SETTLEMENT)

**The constraint:** "Reject fabricated manual payment settlement and preserve all existing financial invariants." The existing `PurchaseIntent` model requires either a Razorpay provider leg (`expected_amount > 0`) or a wallet leg (`wallet_amount > 0` with a `wallet_debit` ledger row). A manual order has **neither**. Therefore the contract below offers two **genuine** options, neither of which fabricates a provider capture.

### 7.1 Option A — Manual order as an un-paid order (recommende
**Do not create a `PurchaseIntent` at order creation.** The order is created with `status='pending'` (no payment intent), and the intent is created only when a payment is posted.

**Flow:**
1. Staff POST `/staff/orders/` with `{order_items: [{product_id, quantity}], shipping_address, contact_phone}` → server validates stock **at this moment** and creates:
   - `Order` with `status='pending'`, `total_price` recomputed from Product rows (server-authoritative, per invariant #1).
   - `OrderItem`s (price captured at creation time).
   - **No** `PurchaseIntent`; **no** stock reservation row.
   - **Idempotency-Key required**; duplicate → 409 `manual_order_conflict`.
2. Staff POST `/staff/orders/{id}/pay/` (new action path, `finance:write`) with `{payment_method: 'bank_transfer'|'cheque'|'credit_account'|'cash', reference}` → creates `Payment` (status `pending`), **no** intent.
3. Staff POST `/staff/orders/{id}/settle/` (new action path, `finance:write`) with `{amount}` → validates `amount == order.total_price` (integer minor units, no tampering), marks Payment `completed` + `verified_at`, **creates `PurchaseIntent` (purpose='manual', state='settled', `expected_amount=0`, `wallet_amount=0`, `request_fingerprint` of the payment terms)** — this is the *only* place a manual intent is born, and it carries **zero gateway and zero wallet legs**, proving the absence of fabricated settlement.
4. Staff POST `/staff/orders/{id}/fulfill/` → `fulfill_order()` advances status (verified-settlement gate satisfied because the manual intent is `settled`).

**How this preserves existing invariants:**
- `require_verified_settlement()` on fulfillment reads the order's intent; a `manual` intent with state `settled` passes, exactly as a wallet-full order does (the existing code already treats `expected_amount=0 && wallet_amount>0` as settled — Option A extends this to `expected_amount=0 && wallet_amount=0 && purpose='manual'`).
- `validate_capture()` is **never** called for manual orders (it would reject `method` != razorpay/wallet), so no fabricated gateway validation occurs.
- Cancellation of a manual order: the existing `OrderViewSet.cancel` checks for `ProviderPaymentClaim.refunds` — a manual intent has no claim, so cancellation proceeds directly to restock (stock must be released on cancellation — **correcting a gap**: the current code requires an intent on cancellation; manual orders need the intent path to exist, which Option A provides).
- Refunds: a manual order can be fully refunded via `/staff/payments/{payment_id}/refund/` → `record_processed_refund()` — append-only, no provider I/O required (the claim exists but has no provider leg; the endpoint should short-circuit the Razorpay call and only record the `ProviderRefund` evidence). **Corrects v1:** earlier I proposed a `purpose='manual'` at **order creation** — that is wrong; the intent must be created **only at settlement**, and it must carry zero legs.

### 7.2 Option B — Manual order with a pending-payment intent (alternative)
Create `PurchaseIntent` (purpose='manual', state='pending', `expected_amount=0`, `wallet_amount=0`) at order creation, then settle at step 3 above. This mirrors the gateway flow's intent-lifecycle and is preferable if the demo must exercise the full intent/cancel/refund path **before** payment. **Tradeoff:** it requires the cancellation path to accept a `pending` manual intent (the current code requires the intent to exist; Option A's "no intent until settlement" breaks cancellation pre-payment). **Recommendation:** Option B for the demo, because it preserves the exact intent lifecycle the existing tests validate.

**Either way — both options are explicit and verified:**
- No `provider_order_id` is ever written for a manual order.
- No Razorpay SDK call is made for a manual order.
- No `payment_method='wallet'` is fabricated.
- The intent's `request_fingerprint` binds the payment terms, preventing replay of a different order's settlement as this order's.

### 7.3 Rejection criteria (explicitly enforced in contract)
| Condition | Response |
|---|---|
| POST manual order with a `total_price` in the payload | **400** — server recomputes from Product rows (invariant #1); client total ignored and rejected as input |
| Manual settlement where `amount != order.total_price` | **400** |
| Manual settlement that sets `payment_method='razorpay'` without a real gateway capture | **403** — `finance:write` scope present but a fabricated gateway marker is rejected by intent-term validation |
| Manual order cancellation where stock is already restored | **409** — idempotency guard (new; not in current code) |

---

## 8. MIGRATION PLAN (READ-ONLY, ADDITIVE, TESTABLE — NO CLAIM OF EXECUTION)

> **Status note:** This section lists migrations and tests that **must be written and reviewed** for the demo. Per constraints, **no migrations were executed, no code was written, no database was mutated, and no Git operations were performed.** Each migration is additive (safe to reverse by dropping in reverse order) and does not touch 0001–0028.

### 8.1 Phase 0 — Isolated B2B environment (prerequisite, non-blocking)
1. Fresh PostgreSQL role + database `eazyshop_b2b_demo` with the `init.sql` grant pattern (non-superuser, `REVOKE ALL ON DATABASE ... FROM PUBLIC`, schema ownership, lock/statement timeouts).
2. Fresh `.env.b2b-demo.*` credential files with **newly generated** passwords — never the `.env.local` values. `setup_local_db.py` refuses to overwrite existing credentials; a new port is required if colliding.
3. Settings copy `ecommerce_platform_b2b/settings.py` (or `--settings` module): different `ALLOWED_HOSTS`/CORS/CSRF origins; `DATABASE_URL` → `eazyshop_b2b_demo`; `RETAIL_MARKETPLACE_ENABLED=False` (see 8.3); demo Razorpay keys (`rzp_test_*`) or **gateway-off mode** (manual orders skip payment entirely — recommended for a zero-cost demo; `RAZORPAY_KEY_ID=local-placeholder` + `RAZORPAY_KEY_SECRET=local-placeholder`).
4. Confirm the existing suite runs against this profile with no failures attributable to additive changes.

### 8.2 Phase 1 — Additive schema migrations (0029–0035)
All `models.py` additions; all migrations additive.

| # | Migration | Tables / changes | Invariant enforced |
|---|---|---|---|
| 0029 | `inventory` foundation | `warehouse` (1 row demo), `product_warehouse_stock` (one row per product; check `available_qty >= 0`), `inventory_ledger` (append-only, index on `(reference_type, reference_id, created_at)`, check `running_balance = prior + delta` **as a NOT VALID deferred trigger** or verified by the writer in the same transaction), `stock_reservation` (check `quantity > 0`, index `created_at`), `staff_device` | Every mutating endpoint writes ledger row + balance update atomically |
| 0030 | `procurement` | `supplier`, `purchase_order` (status check or Choices), `purchase_order_line` (`received_qty <= ordered_qty` check), `goods_receipt`, `goods_receipt_line` | 1:N cardinals; partial receipts allowed; over-receipt blocked |
| 0031 | `wholesale` | `price_tier`, `wholesale_price` ((product,tier) unique), `b2b_customer_profile` (user_id unique FK→User) | Checkout resolves tier price |
| 0032 | `fulfillment` (optional) | `shipment`, `shipment_line` | Subordinate to OrderItem transitions |
| 0033 | `manual settlement` | `PurchaseIntent.purpose` choice `'manual'` (adds a choice; **never alters existing rows**) | Manual intents carry `expected_amount=0`, `wallet_amount=0`, no `provider_order_id` |
| 0034 | `staff auth` | `staff_session` table (optional; deferred) | Server-side revocation only if offline mode needed |
| 0035 | `reporting` | Management command `stock_reconciliation_report` | Read-only, count/summarize only, no PII |

**Data migration (one-time, transactional, reversible):** import existing `Product.stock` → `product_warehouse_stock` (one row per product, `book=available`, `reserved=0`, ledger entry `initial_import`) with an invariant check (`SUM(ledger.delta) = SUM(stock.book)`) before commit. Existing `Order`/`Payment`/`PurchaseIntent`/`GiftCard` rows are untouched (readable through existing queries). **Do not backfill `request_fingerprint` on historical intents** (0028 contract forbids inventing evidence).

### 8.3 Phase 2 — Unmap/retire marketplace surfaces (read-mostly, monitored)
- Unmap vendor routes (`/api/vendor-sales/`, `/vendor/` frontend route) → return 404; monitor 404 metrics for one cycle before deleting.
- Set `RETAIL_MARKETPLACE_ENABLED=False` in the B2B settings; when false: (a) product approval filters become no-op (all products live), (b) vendor fields are ignored on writes, (c) `Seller*` permission classes return `NotAuthenticated` for staff (roles no longer include `seller`). **Corrects v1:** retirement happens behind a feature flag with a monitoring window, not as an immediate delete — this keeps the original marketplace intact on `main`/other branches.
- Deprecate `Product.vendor` (leave the column for historical reads) and the 10/90 `OrderItem` fields (leave for historical reads).

### 8.4 Phase 3 — Feature-flag rollout
Each new capability is gated behind a setting, rolled out one per cycle:
- `B2B_STAFF_API` — staff route tree live.
- `B2B_MANUAL_ORDER` — Option B manual outbound orders.
- `B2B_MANUAL_SETTLEMENT` — `/staff/orders/{id}/settle/` + `purpose='manual'`.
- `B2B_PROCUREMENT` — PO/receipt endpoints.
- `B2B_WHOLESALE_PRICING` — tier price resolution.
- `B2B_LEADER_FIRST_STOCK` — new endpoints write ledger+balance; legacy checkout kept as a legacy path behind a flag until migrated.
- `B2B_STAFF_FULFILLMENT` — staff-only `fulfill`/`cancel` actions.
- `B2B_INVENTORY_REPORTS` — reconciliation reports.

**Corrects v1:** the feature-flag approach makes rollback trivial (set flag False → route tree returns 404) and keeps the marketplace pristine on `main`.

### 8.5 Phase 4 — Tauri binding (blocked pending §6.5 answers)
Backend side is complete as specified in §6.3–§7. The desktop wiring waits on the ten STOQIFY-repo questions. On answers, implement: device registration (admin UI), staff JWT lifecycle, the ≥6 staff endpoints the demo will exercise, and the idempotency-key contract in the desktop's request layer.

### 8.6 Regression-test identification (without claiming execution)
New tests to **write** (location: `api/test_b2b_staff.py` or appended sections in `api/tests.py` — consistent with the existing convention that new tests live in `api/tests.py`):
- `test_staff_scope_403_without_scope` — valid staff token without required scope → 403 on each write endpoint.
- `test_customer_jwt_401_403_on_staff` — customer JWT → 401 Layer-1 on any `/staff/*`; never reaches Layer 2.
- `test_staff_device_inactive_401` — token for an inactive `staff_device` → 401.
- `test_manual_order_server_pricing` — payload `total_price` ignored; order total = server price.
- `test_manual_order_idempotency` — duplicate `Idempotency-Key` → 200 replay (NOT 409); different conflicting key → 409.
- `test_manual_settlement_amount_gate` — settlement amount must equal order total (minor units, integer).
- `test_manual_settlement_no_gateway_leg` — `purpose='manual'`, `expected_amount=0`, `wallet_amount=0`, `provider_order_id=NULL`.
- `test_manual_cancel_restocks_stock` — cancel a manual order → OrderItem cancelled, `product_warehouse_stock` +qty, ledger `ORDER_CANCEL_RELEASE` row.
- `test_receipt_partial_allowed_over_rejected` — partial receipt OK; over-receipt → 400.
- `test_stock_reconciliation_invariant` — `SUM(ledger.delta) − SUM(open reservations) == available_qty`.
- `test_fulfill_scope_gate` — fulfillment_agent cannot issue POs; procurement_agent cannot ship orders.
- `test_manual_refund_no_gateway_io` — refund of a manual payment records `ProviderRefund` evidence without calling the Razorpay SDK.

**Corrects v1:** the demo acceptance criteria below now use the **correct** idempotency semantics (replay 200 on duplicate key, 409 on conflicting key).

---

## 9. P0/P1/P2 MILESTONES — PRIORITIZED AROUND THE SMALLEST REAL END-TO-END DEMO

**P0 milestone = one verified end-to-end workflow:** *staff creates a manual outbound sales order → posts payment → fulfills → cancels → stock reconciles through the ledger.* Everything else in P0 supports proving that workflow's invariants. The **P0 contract** is the EazyShop↔STOQIFY integration contract itself (§6); the desktop implementation is a separate, blocked task.

| Milestone | Scope | Measurable acceptance criteria | Blocked by |
|---|---|---|---|
| **P0 (by Nov 12)** — Isolated B2B profile + manual order E2E | Fresh `eazyshop_b2b_demo` (new credentials, §8.1); migrations 0029–0031 + data import; staff JWT auth (Layer 1+2); manual outbound order flow (Option B) + manual settlement; regression tests above | (1) `manage.py migrate --check` clean on B2B profile; (2) all 224+ existing backend tests + 66+ frontend tests pass against the new schema with failures isolated to un-mapped vendor routes; (3) `/staff/catalog/products/` POST returns 403 with customer JWT and 401 with token lacking `device_id`; (4) POST manual order with wrong `total_price` in payload → 400, order.total = server price; (5) duplicate `Idempotency-Key` on order POST → **200 replay of order id**, a *different* key with same payload → 409; (6) manual settlement rejects `amount != total_price` and never writes `provider_order_id`; (7) cancel manual order → stock +qty via **one ledger row**, invariant §4.1 holds; (8) `stock_reconciliation_report` runs read-only, no PII/provider IDs. | None (backend self-contained) |
| **P0 (by Nov 13)** — STOQIFY integration contract review | Deliver §6 contract to STOQIFY engineers; record answers to the 10 questions in a `STOQIFY-CONTRACT-ANSWERS.md` artifact | (1) Document received from the STOQIFY repo owners confirming endpoint shapes, scope names, IPC mechanism, and token storage; (2) P0 demo workflow demonstrable from the desktop once the answers are in; (3) If any answer invalidates a §6.3 endpoint, the contract is updated before desktop implementation — **no desktop code written against an unconfirmed contract.** | **[STOQIFY REPO NEEDED]** — this P0 sub-task is *contract finalization*, not implementation |
| **P1 (by Nov 14)** — Full B2B surface + procurement | Migrations 0032–0035; procurement endpoints (supplier/PO/receipt); wholesale pricing; staff fulfill/cancel actions; inventory reports | (1) POST PO → issue → partial receipt → stock +qty through ledger; over-receipt → 400; (2) tier price resolves below list for a Gold customer at min-qty; (3) staff `fulfillment_agent` ships an order; non-agent → 403; (4) shipped order cannot be cancelled (invalid transition); (5) `/staff/inventory/ledger/` filters by `reference_type`; (6) dual-approval adjustment blocks single-agent POST over threshold. | None (backend self-contained) |
| **P2 (deferred)** — Desktop wiring & automation | Tauri app implementing §6 (after answers), reservation-expiry aging alert, unified B2B+marketplace deploy | (1) Tauri logs in, creates PO, posts receipt; (2) aging reconciliation report lists claims past threshold by count only. | **[STOQIFY REPO NEEDED]** — actual desktop code; **[DEFERRED]** — no background workers in current contract |

**Nov 14 success definition:** the isolated B2B profile boots, migrations apply, all existing tests pass, the manual order E2E workflow demonstrates server-authoritative pricing, idempotent manual settlement without gateway I/O, ledger-first stock, scope-gated staff access, and the STOQIFY integration contract is finalized and reviewed. **If §6.5 answers are not in hand by Nov 12, P0's desktop sub-task converts to an explicit `[STOQIFY REPO NEEDED]` blocked status** with the unanswered question list attached — **no speculative desktop implementation.**

---

## 10. RISK REGISTER (UPDATED)

| # | Category | Risk | Mitigation |
|---|---|---|---|
| R1 | STOQIFY dependency | P0 desktop sub-task blocked if repo not supplied by Nov 12 | P0 backend half is self-contained; contract documented; desktop explicitly blocked, not assumed |
| R2 | Demo credentials | `.env.local` passwords reused | New `EAZYSHOP_B2B_*` profiles; `setup_local_db.py` refuses overwrite; secrets never printed |
| R3 | SQLite artifact | `db.sqlite3` used instead of isolated Postgres | Documented exclusion; test runner blocks non-Postgres; migration script validates engine |
| R4 | Market**place residue** | Seller/approval/10-90 logic leaks into B2B storefront | Feature-flag retirement (`RETAIL_MARKETPLACE_ENABLED=False`) + 404 monitoring window; delete after 2 cycles |
| R5 | Stock double-deduction | Legacy checkout writes `Product.stock` while B2B writes ledger | Ledger-first B2B path behind flag; legacy kept only if flagged; invariant checked in every regression test |
| R6 | Manual settlement gap | Manual order settlement breaks intent/cancellation/refund paths | Option B creates `purpose='manual'` intent at **settlement** (zero legs); cancellation/refund paths verified against it |
| R7 | Idempotency semantics | Demo client misuses keys (expects 409 on duplicate) | Contract and tests codify the **correct** semantics: duplicate key → 200 replay; conflicting payload → 409 |
| R8 | RBAC leakage | Staff scope reachable via customer JWT | Layer-1 `StaffJWTAuthentication` rejects non-staff tokens before Layer 2; negative tests for every staff endpoint |
| R9 | Test breakage | Additive migrations invalidate existing fixtures | Full suite against new schema before each milestone; trusted-intent fixtures for new financial paths |
| R10 | Over-fetch | Tauri interface over-designed before answers | Contract frozen on §6.5 answers; no desktop code before confirmation |
| R11 | Refund freeze | Partial refunds block fulfillment (existing behavior) | Operator-led reconciliation; `reconciliation_report` flags aged claims; no automation added |
| R12 | Zero-cost constraint | Demo consumes new cloud spend | Local-first recipe (`docker compose` Postgres + `manage.py runserver`); free-tier only if needed |
| R13 | Import integrity | Initial stock import corrupts balances | Transactional import with invariant check before commit |
| R14 | Audit gap | Staff mutations not audited | `log_admin_action` pattern reused on all staff endpoints (user, action, target) |
| R15 | **DRF action misderivation** (v1 defect) | Staff endpoints assumed fewer actions than DRF exposes | All endpoints in §6.3 derived from the verified mixin table in §1.3; read/write scopes split explicitly |

**Highest-severity risks:** R1 (blocks the desktop half), R6 (financial invariant on manual settlement), R5 (stock integrity), R15 (contract accuracy — now corrected).

---

## 11. CORRECTION CLASSIFICATION — EVERY v1 ISSUE TRACKED

| v1 issue | Classification | Resolution |
|---|---|---|
| 1. `OrderViewSet` lacks `create`; fulfill admin-only | **Corrected** | `OrderViewSet` exposes create/list/retrieve/update/partial_update (mixins verified); fulfill via `fulfill_order()` called from any `can_manage_orders()` user; new staff scopes replace implicit gates |
| 2. Fulfillment admin-action-only | **Corrected** | `fulfill_order()` is a plain module function; admin actions reuse it |
| 3. `stock_reservation` table assumed missing but wrongly described | **Corrected** | Confirmed absent; proposed with precise cardinality and single-authoritative-mutation-path |
| 4. Manual order = "wallet-style internal purpose" at creation | **Corrected** | `purpose='manual'` intent created **only at settlement** with zero legs (Option B preferred); no fabricated provider capture |
| 5. Gift cards dismissed vs reviews | **Corrected** | Gift-card engine is a distinct, mature mint/redempt/refund flow; retained as optional staff channel only |
| 6. PUT vs PATCH assumed from design preference | **Corrected** | Both exposed for ModelViewSet; read/write scopes split per §6.3 |
| 7. Product writes admin-only | **Corrected** | Source shows `IsProductOwnerOrAdmin` (owner/admin); B2B re-gates with staff scopes |
| 8. Idempotency duplicate-key → 409 | **Corrected** | Per `idempotency.py`: duplicate key → 200 replay; conflicting payload → 409 |
| 9. `shipment` as competing state machine | **Corrected** | `shipment` is optional and subordinate to `OrderItem.status` |
| 10. Manual refund invokes Razorpay unconditionally | **Corrected** | Manual payments have no gateway leg; refund records evidence only, no SDK call |
| 11. `staff_session` table assumed required | **Corrected** | Deferred until STOQIFY requires server-side revocation |
| 12. STOQIFY desktop presumed in scope for P0 | **Corrected** | P0 = backend + contract; desktop = explicitly `[STOQIFY REPO NEEDED]` blocked |
| 13. Demo credentials visible | **Corrected** | No credential values printed anywhere; new-profile instruction added |
| 14. "STOQIFY is a feature of this repo" | **Corrected** | Explicit statement: STOQIFY is a separate repo; 10 unanswered questions listed |
| 15. Procurement 1:N cardinality ambiguous | **Corrected** | PO:N lines; GR:N lines; supplier:1:N PO explicit |
| 16. Reservation-expiry job assumed | **Corrected** | Deferred; current contract explicitly has none |

---

## 12. REMAINING STOQIFY-DEPENDENT DECISIONS (EXPLICIT MARKER)

Marked `[STOQIFY REPO NEEDED]` in this document: §6.5 (10 questions), §6.6 (offline sync rules if applicable), §8.4 (desktop binding). **Nothing else in this document is contingent on STOQIFY's source.** The entire EazyShop backend contract (§1–§8) is self-contained, derives from actual DRF behavior, and can be implemented and demoed without the desktop.

---

## APPENDIX A — EXACT LINE REFERENCES FOR KEY INVARIANTS (VERIFIED)
- Server pricing + stock reservation: `api/views.py` `create_razorpay_order` (~804–1009); validation/recompute/lock at ~847–906; atomic decrement ~888–896.
- Payment verification + ownership scope: `verify_razorpay_payment` (~1011–1090).
- Settlement: `api/settlement.py` — `create_provider_order` (~17–44), `record_gateway_capture` (~98–138), `settle_gift_capture` (~141–167).
- Refunds: `api/refunds.py` — `record_processed_refund` (~39–113), `reverse_unfulfilled_order`.
- Fulfillment: `api/fulfillment.py` (full file, 39 lines); `Order.save` transitions (~198–245); `OrderItem.save` item transitions (~280–325).
- OrderViewSet: mixins (~571–576); `can_manage_orders`/`can_view_all_orders` (~563–568); `admin-all` (~601–609); `cancel` (~668–799); `update` (~611–640).
- OrderItemViewSet: ReadOnlyModelViewSet → list+retrieve only (~1093–1128), BOLA queryset.
- Payment/WalletTransaction/VendorSales: ReadOnlyModelViewSet (list+retrieve).
- Idempotency: `api/utils/idempotency.py` — lock ~24–41, store ~43–50, release ~52–58, key derivation.
- Auth: `api/authenticate.py` — `CustomCookieAuthentication` + `enforce_csrf`; ambient cookie + bearer CSRF (~25–29).
- Settings: cookie/CORS/CSRF policy (~60–105); `IsolatedPostgresRunner` import.
- Test runner: `ecommerce_platform/test_runner.py` — egress guard + role check.
- Models: `PurchaseIntent` (~535–579), `ProviderPaymentClaim` (~581–593), `ProviderEvent` (~595–604), `ProviderRefund` (~606–619).
- Demo branch delta: `git diff main..demo/b2b-stoqify-2026-11-14 --stat` → 108 files, +16,468 / −3,478 (hardening patch, not B2B).
