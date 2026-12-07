from __future__ import annotations

from hashlib import sha256
from uuid import uuid4
from urllib.parse import urlsplit

from sqlalchemy import inspect, insert, literal, select, text
from sqlalchemy.exc import IntegrityError

from flask import current_app, has_app_context

from app.extensions import db
from app.models import (
    CustomerAccount,
    CustomerNotification,
    CustomerNotificationState,
    CustomerOrderLink,
    Order,
    OrderLocationUpdate,
    OrderStatusHistory,
)

TERMS_NOTIFICATION_STATE_KEY = "terms_acceptance_version"


class CustomerNotificationSchemaError(RuntimeError):
    pass


def _notification_storage_available() -> bool:
    if has_app_context() and current_app.extensions.get("customer_notification_schema_ready") is False:
        current_app.logger.error(
            "customer_notification_skipped schema_not_ready=true"
        )
        return False
    return True


def validate_notification_target_url(target_url: str | None) -> str | None:
    value = (target_url or "").strip()
    if not value:
        return None
    parsed = urlsplit(value)
    if (
        len(value) > 500
        or not value.startswith("/")
        or value.startswith("//")
        or parsed.scheme
        or parsed.netloc
        or "\\" in value
        or any(ord(char) < 32 for char in value)
    ):
        raise ValueError("Notification links must be safe, same-site paths.")
    return value


def ensure_customer_notification_schema(terms_version: str) -> None:
    if not terms_version or len(terms_version) > 255:
        raise ValueError("A valid customer terms version is required.")
    dialect = db.engine.dialect.name
    if dialect not in {"sqlite", "postgresql"}:
        raise CustomerNotificationSchemaError(
            f"Unsupported database dialect for customer notifications: {dialect}"
        )

    with db.engine.begin() as connection:
        if dialect == "postgresql":
            connection.execute(text("SELECT pg_advisory_xact_lock(724930121)"))
        inspector = inspect(connection)
        required_tables = {"customer_account", "order"}
        missing_tables = required_tables - set(inspector.get_table_names())
        if missing_tables:
            raise CustomerNotificationSchemaError(
                "Customer notification setup requires existing table(s): "
                + ", ".join(sorted(missing_tables))
            )

        CustomerNotificationState.__table__.create(bind=connection, checkfirst=True)
        CustomerNotification.__table__.create(bind=connection, checkfirst=True)
        inspector = inspect(connection)
        for model in (CustomerNotificationState, CustomerNotification):
            columns = {column["name"] for column in inspector.get_columns(model.__tablename__)}
            missing_columns = {
                column.name for column in model.__table__.columns
            } - columns
            if missing_columns:
                raise CustomerNotificationSchemaError(
                    f"The {model.__tablename__} table is missing required column(s): "
                    + ", ".join(sorted(missing_columns))
                )
        connection.execute(
            text(
                "INSERT INTO customer_notification_state "
                "(state_key, state_value, created_at, updated_at) "
                "VALUES (:state_key, :state_value, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP) "
                "ON CONFLICT (state_key) DO NOTHING"
            ),
            {
                "state_key": TERMS_NOTIFICATION_STATE_KEY,
                "state_value": terms_version,
            },
        )


def _insert_all_active_accounts(
    *,
    kind: str,
    title: str,
    message: str,
    target_url: str | None,
    dedupe_key: str,
) -> int:
    if not _notification_storage_available():
        raise CustomerNotificationSchemaError(
            "Customer notification storage is not ready."
        )
    statement = insert(CustomerNotification).from_select(
        ["account_id", "kind", "title", "message", "target_url", "dedupe_key"],
        select(
            CustomerAccount.id,
            literal(kind),
            literal(title),
            literal(message),
            literal(target_url),
            literal(dedupe_key),
        ).where(CustomerAccount.active.is_(True)),
    )
    result = db.session.execute(statement)
    return max(result.rowcount or 0, 0)


def sync_terms_update_notifications(terms_version: str) -> int:
    if not terms_version or len(terms_version) > 255:
        raise ValueError("A valid customer terms version is required.")
    state = (
        CustomerNotificationState.query.filter_by(
            state_key=TERMS_NOTIFICATION_STATE_KEY
        )
        .with_for_update()
        .first()
    )
    if state is None:
        db.session.add(CustomerNotificationState(
            state_key=TERMS_NOTIFICATION_STATE_KEY,
            state_value=terms_version,
        ))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            state = CustomerNotificationState.query.filter_by(
                state_key=TERMS_NOTIFICATION_STATE_KEY
            ).with_for_update().first()
            if state is None:
                raise
        else:
            return 0

    if state.state_value == terms_version:
        return 0

    transition_hash = sha256(
        f"{state.state_value}\0{terms_version}".encode("utf-8")
    ).hexdigest()
    recipients = _insert_all_active_accounts(
        kind="terms_update",
        title="Terms and Conditions updated",
        message=(
            "We have updated our Terms and Conditions. Review the latest terms "
            "and any changes that may affect your account."
        ),
        target_url="/terms",
        dedupe_key=f"terms-update:{transition_hash}",
    )
    state.state_value = terms_version
    db.session.commit()
    return recipients


def send_admin_broadcast(
    title: str,
    message: str,
    target_url: str | None = None,
) -> int:
    target_url = validate_notification_target_url(target_url)
    if not _notification_storage_available():
        raise CustomerNotificationSchemaError(
            "Customer notification storage is not ready."
        )
    dedupe_key = f"admin-broadcast:{uuid4().hex}"
    return _insert_all_active_accounts(
        kind="admin_broadcast",
        title=title,
        message=message,
        target_url=target_url,
        dedupe_key=dedupe_key,
    )


def _active_account_for_order(order: Order) -> CustomerAccount | None:
    if not _notification_storage_available():
        return None
    link = CustomerOrderLink.query.filter_by(order_id=order.id).first()
    if link is None:
        return None
    return CustomerAccount.query.filter_by(id=link.account_id, active=True).first()


def notify_order_status_update(
    order: Order,
    event: OrderStatusHistory,
) -> bool:
    if event.field != "status":
        return False
    account = _active_account_for_order(order)
    if account is None:
        return False
    db.session.add(CustomerNotification(
        account_id=account.id,
        order_id=order.id,
        kind="order_status",
        title="Order progress updated",
        message=f"Order {order.reference} is now {event.new_value}.",
        target_url="/account/",
        dedupe_key=f"order-status:{event.id}",
    ))
    return True


def notify_payment_status_update(order: Order, previous_status: str) -> bool:
    if previous_status == order.payment_status:
        return False
    account = _active_account_for_order(order)
    if account is None:
        return False
    db.session.add(CustomerNotification(
        account_id=account.id,
        order_id=order.id,
        kind="payment_status",
        title="Payment status updated",
        message=f"Payment for order {order.reference} is now {order.payment_status}.",
        target_url="/account/",
        dedupe_key=f"payment-status:{order.id}:{uuid4().hex}",
    ))
    return True


def notify_order_location_update(
    order: Order,
    location_update: OrderLocationUpdate,
) -> bool:
    account = _active_account_for_order(order)
    if account is None:
        return False
    db.session.add(CustomerNotification(
        account_id=account.id,
        order_id=order.id,
        kind="order_status",
        title="Delivery progress updated",
        message=f"The delivery progress for order {order.reference} was updated.",
        target_url="/account/",
        dedupe_key=f"order-location:{location_update.id}",
    ))
    return True
