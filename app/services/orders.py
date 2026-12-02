from datetime import datetime
from secrets import token_hex
from sqlalchemy import func, select
from app.extensions import db
from app.models import CustomerProfile, Expense, FinancialAuditEvent, LoyaltyTransaction, Order, OrderItem, OrderStatusHistory, PaymentAttempt, PaymentTransaction, Product, ProductVariant, RefundRequest
from .cart import validate_cart
from .referrals import normalize_phone

FULFILMENT_STATUSES = ["Order received", "Awaiting payment", "Payment confirmed", "Preparing order", "Ready for collection", "Out for delivery", "Completed", "Cancelled"]
PAYMENT_STATUSES = ["Awaiting payment", "Payment reported", "Processing", "Paid", "Failed", "Cancelled", "Unknown", "Reconciliation required", "Refund requested", "Refund processing", "Partially refunded", "Refunded", "Refund failed"]
COMPLETED_STATUSES = ["Completed"]
ACTIVE_SALE_STATUSES = ["Payment confirmed", "Preparing order", "Ready for collection", "Out for delivery", "Completed"]
TRACKING_STEP_COPY = {
    "Order received": "Your order has been received and is waiting for seller review.",
    "Awaiting payment": "The seller is checking payment or waiting for payment details.",
    "Payment confirmed": "Payment has been confirmed for this order.",
    "Preparing order": "Your items are being prepared.",
    "Ready for collection": "Your order is ready. Use the collection instructions below.",
    "Out for delivery": "Your order is on the way. Keep your phone nearby for delivery updates.",
    "Completed": "Your order has been completed.",
    "Cancelled": "This order has been cancelled. Contact the seller if you need help.",
}
ORDER_STATUS_TRANSITIONS = {
    "Order received": {"Awaiting payment", "Payment confirmed", "Preparing order", "Cancelled"},
    "Awaiting payment": {"Payment confirmed", "Preparing order", "Cancelled"},
    "Payment confirmed": {"Preparing order", "Ready for collection", "Out for delivery", "Cancelled"},
    "Preparing order": {"Ready for collection", "Out for delivery", "Cancelled"},
    "Ready for collection": {"Completed", "Cancelled"},
    "Out for delivery": {"Completed", "Cancelled"},
    "Completed": set(),
    "Cancelled": set(),
}


def order_progress_steps(order):
    if not order:
        return []

    base_steps = ["Order received", "Awaiting payment", "Payment confirmed", "Preparing order"]
    if order.fulfilment_method in {"Collection", "Pickup point"}:
        base_steps.append("Ready for collection")
    else:
        base_steps.append("Out for delivery")
    base_steps.append("Completed")

    status_events = [event for event in order.history if event.field == "status"]
    history_by_status = {}
    for event in sorted(status_events, key=lambda item: item.created_at):
        history_by_status[event.new_value] = event

    paid_times = [
        event.created_at
        for event in order.history
        if event.field == "payment_status"
        and event.new_value == "Paid"
        and event.created_at
    ]
    paid_times.extend(
        attempt.confirmed_at
        for attempt in order.payment_attempts
        if attempt.status == "verified" and attempt.confirmed_at
    )
    payment_confirmed_at = max(paid_times, default=None)
    if not payment_confirmed_at and order.payment_status == "Paid":
        payment_confirmed_at = order.updated_at or order.created_at
    payment_confirmed = order.payment_status == "Paid" or bool(paid_times)

    cancelled = order.status == "Cancelled"
    cancelled_events = [event for event in status_events if event.new_value == "Cancelled"]
    cancelled_event = max(cancelled_events, key=lambda event: event.created_at, default=None)
    progress_status = order.status
    if cancelled:
        progress_status = (
            cancelled_event.old_value
            if cancelled_event and cancelled_event.old_value in base_steps
            else "Order received"
        )
    current_index = base_steps.index(progress_status) if progress_status in base_steps else 0
    if payment_confirmed:
        current_index = max(current_index, base_steps.index("Payment confirmed"))

    steps = []
    for index, status in enumerate(base_steps):
        event = history_by_status.get(status)
        if cancelled:
            state = "done" if index <= current_index else "upcoming"
        else:
            state = (
                "current"
                if index == current_index
                else "done"
                if index < current_index
                else "upcoming"
            )
        state_label = {"done": "Completed", "current": "In progress", "upcoming": "Pending"}[state]
        step_time = event.created_at if event else None
        if status == "Order received" and step_time is None:
            step_time = order.created_at
        elif status == "Payment confirmed":
            step_time = step_time or payment_confirmed_at
        elif state in {"done", "current"} and status == order.status:
            step_time = step_time or order.updated_at or order.created_at
        steps.append(
            {
                "label": status,
                "description": TRACKING_STEP_COPY[status],
                "time": step_time,
                "state": state,
                "state_label": state_label,
            }
        )

    if cancelled:
        steps.append(
            {
                "label": "Cancelled",
                "description": TRACKING_STEP_COPY["Cancelled"],
                "time": (
                    cancelled_event.created_at
                    if cancelled_event
                    else order.updated_at or order.created_at
                ),
                "state": "current",
                "state_label": "Cancelled",
            }
        )
    return steps


def fulfilment_type(fulfilment_method):
    normalized = " ".join((fulfilment_method or "").strip().lower().split())
    if normalized in {"collection", "pickup point"}:
        return "collection"
    if normalized in {"delivery", "nearby delivery"}:
        return "delivery"
    return None


def validate_order_status_transition(order, new_status, payment_status=None):
    if new_status not in FULFILMENT_STATUSES:
        raise ValueError("Choose a valid order status.")
    if new_status == order.status:
        return
    if new_status not in ORDER_STATUS_TRANSITIONS.get(order.status, set()):
        raise ValueError(f"Order status cannot change from {order.status} to {new_status}.")
    order_fulfilment = fulfilment_type(order.fulfilment_method)
    if new_status == "Ready for collection" and order_fulfilment != "collection":
        raise ValueError("Only collection orders can be marked ready for collection.")
    if new_status == "Out for delivery" and order_fulfilment != "delivery":
        raise ValueError("Only delivery orders can be marked out for delivery.")
    effective_payment_status = payment_status or order.payment_status
    if new_status in {"Payment confirmed", "Ready for collection", "Out for delivery", "Completed"} and effective_payment_status != "Paid":
        raise ValueError("Confirm payment before marking payment confirmed or moving this order to fulfilment or completion.")


def allowed_order_statuses(order):
    """Return only the current status and valid next admin choices."""
    options = [order.status]
    for candidate in FULFILMENT_STATUSES:
        if candidate == order.status:
            continue
        try:
            validate_order_status_transition(order, candidate)
        except ValueError:
            if candidate == "Payment confirmed" and order.status in {
                "Order received",
                "Awaiting payment",
            }:
                options.append(candidate)
            continue
        options.append(candidate)
    return options

def make_reference():
    return "FITYSTORES-" + datetime.utcnow().strftime("%y%m%d") + "-" + token_hex(3).upper()

def create_checkout_order(raw_items, customer_name, customer_phone, fulfilment_method, instructions, payment_reference="", payment_proof_filename="", referral_code="", customer_account_id=None, delivery_details=None, payment_method="Manual M-Pesa", payment_idempotency_key=""):
    validation = validate_cart(raw_items)
    if not validation.lines:
        return None, validation
    referral_code = (referral_code or "").strip().upper()
    referrer = CustomerProfile.query.filter_by(referral_code=referral_code).first() if referral_code else None
    delivery_details = delivery_details or {}
    order = Order(
        reference=make_reference(),
        customer_name=(customer_name or "").strip(),
        customer_phone=(customer_phone or "").strip(),
        fulfilment_method=fulfilment_method,
        instructions=(instructions or "").strip(),
        delivery_country=delivery_details.get("country", "Kenya"),
        delivery_county=delivery_details.get("county", ""),
        delivery_town=delivery_details.get("town", ""),
        delivery_estate=delivery_details.get("estate", ""),
        delivery_street=delivery_details.get("street", ""),
        delivery_landmark=delivery_details.get("landmark", ""),
        delivery_latitude=delivery_details.get("latitude"),
        delivery_longitude=delivery_details.get("longitude"),
        total_cents=validation.total_cents,
        has_unconfirmed_prices=validation.has_unconfirmed_prices,
        referral_code=referral_code if referrer else "",
        referrer_key=referrer.phone if referrer else "",
        payment_reference=(payment_reference or "").strip(),
        payment_proof_filename=(payment_proof_filename or "").strip(),
        payment_status="Payment reported" if ((payment_reference or "").strip() or (payment_proof_filename or "").strip()) else "Awaiting payment",
        status="Order received",
    )
    for line in validation.lines:
        if line.variant:
            line.variant.reserved_quantity = (line.variant.reserved_quantity or 0) + line.quantity
        else:
            line.product.reserved_quantity = (line.product.reserved_quantity or 0) + line.quantity
        item = OrderItem(
            product=line.product,
            product_name=line.product.name,
            variant=line.variant,
            variant_label=line.variant_label,
            sku=(line.variant.sku if line.variant and line.variant.sku else line.product.sku) or "",
            quantity=line.quantity,
            price_cents=line.unit_price_cents,
            subtotal_cents=line.subtotal_cents,
            unit_cost_cents=(line.variant.unit_cost_cents if line.variant and line.variant.unit_cost_cents is not None else line.product.unit_cost_cents),
            size=line.variant.size if line.variant else getattr(line, "size", ""),
            color=line.variant.color if line.variant else getattr(line, "color", ""),
        )
        order.items.append(item)
    db.session.add(order)
    db.session.flush()
    if customer_account_id:
        from app.models import CustomerOrderLink
        db.session.add(CustomerOrderLink(account_id=customer_account_id, order_id=order.id))
    db.session.add(OrderStatusHistory(order=order, field="status", old_value="", new_value=order.status, note="Order created from checkout."))
    stk_push = payment_method == "Daraja STK Push"
    if stk_push:
        order.payment_status = "Processing"
    db.session.add(PaymentAttempt(
        order=order,
        idempotency_key=payment_idempotency_key or None,
        provider="Daraja STK Push" if stk_push else "Manual M-Pesa",
        expected_amount_cents=order.total_cents,
        customer_phone=order.customer_phone,
        status="initiating" if stk_push else ("pending" if order.payment_status == "Awaiting payment" else "reconciliation_required"),
        payment_method="Daraja STK Push" if stk_push else "Manual M-Pesa",
        initiated_at=datetime.utcnow(),
        result_description="Starting M-Pesa STK Push." if stk_push else ("Manual customer payment reference/proof captured." if order.payment_status == "Payment reported" else "Awaiting customer payment."),
    ))
    db.session.commit()
    return order, validation

def update_order_status(order, status=None, payment_status=None, notes=None, admin=None):
    db.session.refresh(order, with_for_update=True)
    changes = []
    status_changed = bool(status and status != order.status)
    if status_changed:
        validate_order_status_transition(order, status, payment_status=payment_status)
        changes.append(("status", order.status, status))
        order.status = status
    if payment_status and payment_status != order.payment_status:
        changes.append(("payment_status", order.payment_status, payment_status))
        order.payment_status = payment_status
    if notes is not None:
        order.notes = notes
    for field, old, new in changes:
        db.session.add(OrderStatusHistory(order=order, admin=admin if getattr(admin, "is_authenticated", False) else None, field=field, old_value=old, new_value=new, note=notes or ""))
    if status_changed and status == "Completed":
        release_reserved_stock(order, complete_sale=True)
    if status_changed and status == "Cancelled":
        release_reserved_stock(order, complete_sale=False)
    return changes

def release_reserved_stock(order, complete_sale):
    quantities_by_stock = {}
    for item in order.items:
        stock_item = item.variant or item.product
        if not stock_item:
            continue
        model = ProductVariant if item.variant else Product
        key = (model.__tablename__, stock_item.id)
        if key not in quantities_by_stock:
            quantities_by_stock[key] = (model, item.quantity)
        else:
            current_model, quantity = quantities_by_stock[key]
            quantities_by_stock[key] = (current_model, quantity + item.quantity)

    for (table_name, stock_id), (model, quantity) in sorted(quantities_by_stock.items()):
        stock_item = db.session.execute(
            select(model).where(model.id == stock_id).with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if not stock_item:
            continue
        reserved_release = min(max(stock_item.reserved_quantity or 0, 0), quantity)
        stock_item.reserved_quantity = max(0, (stock_item.reserved_quantity or 0) - reserved_release)
        if complete_sale:
            if stock_item.stock_quantity < quantity:
                raise ValueError("Reserved inventory is no longer sufficient to complete this order.")
            new_quantity = stock_item.stock_quantity - quantity
            if new_quantity != stock_item.stock_quantity:
                stock_item.stock_quantity = new_quantity
        db.session.add(stock_item)

def sales_summary(start=None, end=None):
    query = Order.query.filter(Order.status.in_(ACTIVE_SALE_STATUSES), Order.payment_status == "Paid")
    if start:
        query = query.filter(Order.created_at >= start)
    if end:
        query = query.filter(Order.created_at <= end)
    orders = query.all()
    gross = sum(order.total_cents or 0 for order in orders if not order.has_unconfirmed_prices)
    cogs = 0
    missing_costs = False
    units = 0
    for order in orders:
        for item in order.items:
            units += item.quantity
            if item.unit_cost_cents is None:
                missing_costs = True
            else:
                cogs += item.unit_cost_cents * item.quantity
    expenses = Expense.query.filter_by(voided=False)
    if start:
        expenses = expenses.filter(Expense.incurred_on >= start.date())
    if end:
        expenses = expenses.filter(Expense.incurred_on <= end.date())
    expense_total = sum(expense.amount_cents for expense in expenses.all())
    verified = PaymentTransaction.query.filter_by(status="verified")
    if start:
        verified = verified.filter(PaymentTransaction.created_at >= start)
    if end:
        verified = verified.filter(PaymentTransaction.created_at <= end)
    verified_total = sum(transaction.amount_cents for transaction in verified.all())
    inventory_value = 0
    missing_inventory_costs = 0
    for product in Product.query.all():
        if product.active_variants:
            for variant in product.active_variants:
                cost = variant.unit_cost_cents if variant.unit_cost_cents is not None else product.unit_cost_cents
                if cost is None:
                    if variant.available_quantity:
                        missing_inventory_costs += 1
                else:
                    inventory_value += variant.available_quantity * cost
        elif product.unit_cost_cents is None:
            if product.available_quantity:
                missing_inventory_costs += 1
        else:
            inventory_value += product.available_quantity * product.unit_cost_cents
    unpaid = sum(order.total_cents or 0 for order in Order.query.filter(Order.payment_status != "Paid").all() if not order.has_unconfirmed_prices)
    gross_profit = gross - cogs
    return {
        "gross_cents": gross,
        "net_sales_cents": gross,
        "cogs_cents": cogs,
        "gross_profit_cents": gross_profit,
        "expenses_cents": expense_total,
        "estimated_net_profit_cents": gross_profit - expense_total,
        "order_count": len(orders),
        "units_sold": units,
        "missing_costs": missing_costs,
        "inventory_value_cents": inventory_value,
        "missing_inventory_costs": missing_inventory_costs,
        "outstanding_unpaid_cents": unpaid,
        "verified_mpesa_cents": verified_total,
        "discrepancy_count": PaymentTransaction.query.filter(PaymentTransaction.discrepancy != "").count(),
    }

def order_refunded_cents(order):
    return sum(refund.amount_cents for refund in RefundRequest.query.filter(RefundRequest.order_id == order.id, RefundRequest.status == "completed").all())

def refundable_cents(order):
    if order.payment_status not in {"Paid", "Partially refunded", "Refund requested", "Refund processing"}:
        return 0
    return max(0, (order.total_cents or 0) - order_refunded_cents(order))

def loyalty_customer_key(order):
    return (order.customer_phone or order.customer_name or "").strip().lower()

def award_loyalty_for_order(order, settings, admin=None):
    total_awarded = 0
    if order.total_cents and order.payment_status == "Paid":
        key = loyalty_customer_key(order)
        if settings.loyalty_enabled and key:
            existing = LoyaltyTransaction.query.filter_by(order_id=order.id, transaction_type="earn", status="posted").first()
            points = ((order.total_cents or 0) // 10000) * max(0, settings.loyalty_points_per_100 or 0)
            if not existing and points > 0:
                db.session.add(LoyaltyTransaction(customer_key=key, order=order, transaction_type="earn", points=points, reason="Verified paid order", admin=admin if getattr(admin, "is_authenticated", False) else None))
                db.session.add(FinancialAuditEvent(admin=admin if getattr(admin, "is_authenticated", False) else None, event_type="loyalty_awarded", entity_type="Order", entity_id=order.id, note=f"Awarded {points} point(s)"))
                total_awarded += points
        total_awarded += award_referral_for_order(order, settings, admin)
    return total_awarded


def award_referral_for_order(order, settings, admin=None):
    if not settings.referral_enabled or not order.total_cents or order.payment_status != "Paid" or not order.referrer_key:
        return 0
    customer_phone = normalize_phone(order.customer_phone)
    referrer_phone = normalize_phone(order.referrer_key)
    if customer_phone and referrer_phone and customer_phone == referrer_phone:
        return 0
    if settings.referral_min_order_cents and order.total_cents < settings.referral_min_order_cents:
        return 0
    existing = LoyaltyTransaction.query.filter_by(order_id=order.id, transaction_type="referral_order", status="posted").first()
    if existing:
        return 0
    points = max(0, settings.referral_reward_points or 0)
    if points <= 0:
        return 0
    db.session.add(LoyaltyTransaction(customer_key=order.referrer_key, order=order, transaction_type="referral_order", points=points, reason=f"Referral order {order.reference}", admin=admin if getattr(admin, "is_authenticated", False) else None))
    db.session.add(FinancialAuditEvent(admin=admin if getattr(admin, "is_authenticated", False) else None, event_type="referral_awarded", entity_type="Order", entity_id=order.id, note=f"Awarded {points} referral point(s) to {order.referrer_key}"))
    return points

