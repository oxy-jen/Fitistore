"""Prepare factual generated campaigns and optionally schedule them behind explicit gates."""
from __future__ import annotations

import html
import json
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import (
    AdminUser, CustomerAccount, CustomerCart, CustomerOrderLink,
    EmailCampaign, InventoryMovement, MarketingAutomationSettings, Order, OrderItem, Product,
)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _description(value: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", value or "")).split())[:1200]


def _available(product: Product) -> bool:
    return bool(product.active and product.display_stock_quantity > 0)


def _cart_products(cart: CustomerCart) -> list[Product]:
    try:
        from app.services.cart import selected_cart_items, validate_cart
        validation = validate_cart(selected_cart_items(json.loads(cart.items_json or "[]")))
    except (TypeError, ValueError):
        return []
    products = []
    for line in validation.lines:
        if line.product and line.product.id not in {item.id for item in products} and _available(line.product) and line.stock_quantity > 0:
            products.append(line.product)
    return products[:5]


def cart_has_terminal_order(cart: CustomerCart, products: list[Product]) -> bool:
    """Exclude a cart episode if a linked terminal order contains one of its items."""
    product_ids = [product.id for product in products]
    if not product_ids:
        return True
    terminal = func.lower(Order.status).in_(("completed", "cancelled")) | func.lower(Order.payment_status).in_(("cancelled", "refunded"))
    return bool(
        CustomerOrderLink.query.join(Order, Order.id == CustomerOrderLink.order_id)
        .join(OrderItem, OrderItem.order_id == Order.id)
        .filter(
            CustomerOrderLink.account_id == cart.account_id,
            Order.created_at >= cart.updated_at,
            OrderItem.product_id.in_(product_ids), terminal,
        ).first()
    )


def _cart_threshold(settings: MarketingAutomationSettings | None = None) -> timedelta:
    from flask import current_app
    settings = settings or db.session.get(MarketingAutomationSettings, 1)
    configured_minutes = (
        settings.abandoned_cart_minutes if settings
        else current_app.config.get("EMAIL_MARKETING_ABANDONED_CART_IDLE_MINUTES", 180)
    )
    minutes = max(5, min(10080, int(configured_minutes)))
    return timedelta(minutes=minutes)


def cart_is_preparable(
    cart: CustomerCart, now: datetime, *,
    settings: MarketingAutomationSettings | None = None,
) -> tuple[bool, str, list[Product]]:
    if cart.checkout_until and cart.checkout_until > now:
        return False, "checkout_in_progress", []
    if cart.reminder_sent_at:
        return False, "reminder_already_sent", []
    if cart.updated_at > now - _cart_threshold(settings):
        return False, "cart_not_idle", []
    products = _cart_products(cart)
    if not products:
        return False, "no_available_cart_items", []
    if cart_has_terminal_order(cart, products):
        return False, "terminal_order_exists", []
    return True, "", products


def _campaign_key(source: str, reference: str) -> str:
    return f"prepare:{source}:{reference}"


def _save_generated_draft(*, admin: AdminUser, source: str, key_ref: str,
                          name: str, subject: str, body: str,
                          campaign_type: str, products: list[Product],
                          reason: str, reference: dict | None = None) -> bool:
    key = _campaign_key(source, key_ref)
    if EmailCampaign.query.filter_by(generation_key=key).first():
        return False
    campaign = EmailCampaign(
        name=name[:120], subject=subject[:200], body=body[:5000],
        campaign_type=campaign_type,
        product_ids_json=json.dumps([product.id for product in products[:10]]),
        status="draft", created_by_id=admin.id,
        generation_key=key, generation_source=source,
        generation_reason=reason[:255],
        generation_reference=json.dumps(reference, separators=(",", ":")) if reference else None,
    )
    try:
        with db.session.begin_nested():
            db.session.add(campaign)
            db.session.flush()
    except IntegrityError:
        # The unique partial index is the cross-worker idempotency authority.
        return False
    return True


def _eligible_cart_accounts(
    now: datetime, settings: MarketingAutomationSettings | None = None,
):
    from app.services.marketing_eligibility import evaluate_marketing_eligibility
    last_id = 0
    threshold = _cart_threshold(settings)
    while True:
        carts = CustomerCart.query.join(CustomerAccount).filter(
            CustomerCart.id > last_id, CustomerAccount.active.is_(True),
            CustomerCart.items_json != "[]",
            CustomerCart.reminder_sent_at.is_(None),
            CustomerCart.updated_at <= now - threshold,
            (CustomerCart.checkout_until.is_(None)) | (CustomerCart.checkout_until <= now),
        ).order_by(CustomerCart.id).limit(100).all()
        if not carts:
            break
        for cart in carts:
            last_id = cart.id
            account = db.session.get(CustomerAccount, cart.account_id)
            if not account or not evaluate_marketing_eligibility(account, now=now).eligible:
                continue
            valid, _reason, products = cart_is_preparable(cart, now, settings=settings)
            if valid:
                yield cart, products


def prepare_marketing_campaign_drafts(*, now: datetime | None = None) -> dict:
    """Prepare generated campaigns and optionally schedule them behind independent gates."""
    from flask import current_app
    if not current_app.config.get("EMAIL_MARKETING_PREPARATION_ENABLED", False):
        return {"status": "disabled", "created": 0,
                "new_arrivals": 0, "abandoned_carts": 0, "daily_goodies": 0, "weekly_picks": 0,
                "product_digest": 0, "re_engagement": 0,
                "special_offers": 0, "auto_schedule": {"status": "disabled", "scheduled": 0, "skipped": 0}}

    now = now or _now()
    admin = AdminUser.query.order_by(AdminUser.id).first()
    if not admin:
        return {"status": "no_admin", "created": 0,
                "new_arrivals": 0, "abandoned_carts": 0, "daily_goodies": 0, "weekly_picks": 0,
                "product_digest": 0, "re_engagement": 0,
                "special_offers": 0, "auto_schedule": {"status": "disabled", "scheduled": 0, "skipped": 0}}

    settings = db.session.get(MarketingAutomationSettings, 1)
    from app.services.marketing_automation import automation_schedule_state
    schedule_state = automation_schedule_state(settings, now)
    created = {
        "new_arrivals": 0, "abandoned_carts": 0, "daily_goodies": 0,
        "weekly_picks": 0, "special_offers": 0, "product_digest": 0,
        "re_engagement": 0,
    }
    lookback_days = max(1, min(30, int(current_app.config.get("EMAIL_MARKETING_NEW_ARRIVAL_LOOKBACK_DAYS", 7))))
    lookback_start = now - timedelta(days=lookback_days)
    last_product_id = 0
    while created["new_arrivals"] < 200:
        recent_products = Product.query.filter(
            Product.id > last_product_id, Product.active.is_(True),
            or_(
                Product.created_at >= lookback_start,
                Product.id.in_(select(InventoryMovement.product_id).where(
                    InventoryMovement.created_at >= lookback_start,
                    InventoryMovement.change > 0,
                )),
            ),
        ).order_by(Product.id).limit(100).all()
        if not recent_products:
            break
        for product in recent_products:
            last_product_id = product.id
            if not _available(product):
                continue
            description = _description(product.description)
            factual_body = f"New product: {product.name}."
            if description:
                factual_body += "\n\n" + description
            added_recently = product.created_at >= lookback_start
            reason = (
                f"Recently listed and currently available within the {lookback_days}-day arrival window."
                if added_recently else
                f"A positive inventory movement was recorded within the {lookback_days}-day window; the product is currently available."
            )
            if _save_generated_draft(
                admin=admin, source="new_arrival", key_ref=f"product:{product.id}",
                name=f"New arrival: {product.name}", subject=f"New at FityStores: {product.name}",
                body=factual_body, campaign_type="new_product", products=[product],
                reason=reason,
            ):
                created["new_arrivals"] += 1
                if created["new_arrivals"] >= 200:
                    break

    for cart, products in _eligible_cart_accounts(now, settings=settings):
        episode = (cart.episode_key or cart.updated_at.isoformat())[:64]
        key_ref = f"cart:{cart.id}:{episode}"
        reason = (
            f"Cart inactive for at least {int(_cart_threshold(settings).total_seconds() // 60)} minutes; "
            f"{len(products)} currently available item(s)."
        )
        if _save_generated_draft(
            admin=admin, source="abandoned_cart", key_ref=key_ref,
            name=f"Abandoned cart follow-up — {now:%Y-%m-%d} #{cart.id}",
            subject="Still interested in your FityStores picks?",
            body="Your cart is still available to review. Item availability and prices may change.",
            campaign_type="abandoned_cart", products=[], reason=reason,
            reference={"cart_id": cart.id, "episode_key": episode},
        ):
            created["abandoned_carts"] += 1
            if created["abandoned_carts"] >= 100:
                break

    # Generate offer campaigns only from a real current markdown. The
    # scheduler and dispatcher revalidate active stock and current prices.
    offer_products = Product.query.filter(
        Product.active.is_(True),
        Product.price_cents.is_not(None),
        Product.previous_price_cents.is_not(None),
        Product.previous_price_cents > Product.price_cents,
    ).order_by(Product.id).limit(100).all()
    for product in offer_products:
        if not _available(product):
            continue
        if _save_generated_draft(
            admin=admin, source="special_offer", key_ref=f"product:{product.id}",
            name=f"Special offer: {product.name}",
            subject=f"Special prices at FityStores: {product.name}",
            body=f"A reduced price is currently listed for {product.name}. Check the product page for the current price and availability.",
            campaign_type="special_offer", products=[product],
            reason="A current product price is lower than its recorded previous price; price and stock are checked again before dispatch.",
        ):
            created["special_offers"] += 1

    if "product_digest" in schedule_state["due_types"] and (
        current_app.config.get("EMAIL_MARKETING_NEW_PRODUCTS_ENABLED", False)
        or current_app.config.get("EMAIL_MARKETING_OFFERS_ENABLED", False)
    ):
        daily_key = schedule_state["daily_key"]
        if not EmailCampaign.query.filter_by(
            generation_key=_campaign_key("product_digest", daily_key),
        ).first():
            arrival_ids = []
            if current_app.config.get("EMAIL_MARKETING_NEW_PRODUCTS_ENABLED", False):
                arrivals = Product.query.filter(
                    Product.active.is_(True),
                    or_(
                        Product.created_at >= lookback_start,
                        Product.id.in_(select(InventoryMovement.product_id).where(
                            InventoryMovement.created_at >= lookback_start,
                            InventoryMovement.change > 0,
                        )),
                    ),
                ).order_by(Product.created_at.desc(), Product.id.desc()).limit(100).all()
                arrival_ids = [product.id for product in arrivals if _available(product)][:5]

            offer_ids = []
            if current_app.config.get("EMAIL_MARKETING_OFFERS_ENABLED", False):
                current_offers = Product.query.filter(
                    Product.active.is_(True),
                    Product.price_cents.is_not(None),
                    Product.previous_price_cents.is_not(None),
                    Product.previous_price_cents > Product.price_cents,
                ).order_by(Product.id).limit(100).all()
                offer_ids = [product.id for product in current_offers if _available(product)][:5]

            products_by_id = {
                product.id: product
                for product in Product.query.filter(
                    Product.id.in_(list(dict.fromkeys(arrival_ids + offer_ids))),
                    Product.active.is_(True),
                ).all()
            }
            digest_products = [
                products_by_id[product_id]
                for product_id in dict.fromkeys(arrival_ids + offer_ids)
                if product_id in products_by_id
            ][:10]
            if settings and settings.daily_goodies_enabled and len(digest_products) < 10:
                from app.services.marketing_automation import _choose_products
                goodie_products, _intro = _choose_products(
                    "daily_goodies",
                    day_index=schedule_state["local_now"].timetuple().tm_yday,
                )
                known_ids = {product.id for product in digest_products}
                digest_products.extend(
                    product for product in goodie_products
                    if product.id not in known_ids and _available(product)
                )
                digest_products = digest_products[:10]

            if arrival_ids or offer_ids:
                if _save_generated_draft(
                    admin=admin, source="product_digest", key_ref=daily_key,
                    name=f"New arrivals and offers — {daily_key}",
                    subject="New arrivals and current offers at FityStores",
                    body=(
                        "Here are new or recently available products, current offers, "
                        "and today's selected FityStore picks. Prices and availability "
                        "may change; check each product page for current details."
                    ),
                    campaign_type="product_digest", products=digest_products,
                    reason=(
                        f"Daily digest includes {len(arrival_ids)} recent arrival(s) "
                        f"and {len(offer_ids)} current offer(s); product data is rechecked before dispatch."
                    ),
                    reference={
                        "new_arrival_product_ids": arrival_ids,
                        "offer_product_ids": offer_ids,
                        "lookback_days": lookback_days,
                    },
                ):
                    created["product_digest"] += 1

    if ("re_engagement" in schedule_state["due_types"]
            and settings and settings.re_engagement_enabled):
        daily_key = schedule_state["daily_key"]
        existing = EmailCampaign.query.filter_by(
            generation_key=_campaign_key("re_engagement", daily_key),
        ).first()
        if not existing:
            from app.services.marketing_campaigns import audience_snapshot
            preview_campaign = EmailCampaign(
                name="Re-engagement preview", subject="See what's new at FityStores",
                body="Take a look at what's currently available at FityStores.",
                campaign_type="re_engagement", product_ids_json="[]",
            )
            try:
                _accounts, eligible, _exclusions = audience_snapshot(preview_campaign, now)
            except ValueError as exc:
                eligible = []
                from flask import current_app
                current_app.logger.info(
                    "re_engagement_draft_not_prepared reason=%s", str(exc)[:180],
                )
            if eligible and _save_generated_draft(
                admin=admin, source="re_engagement", key_ref=daily_key,
                name=f"Re-engagement — {daily_key}",
                subject="See what's new at FityStores",
                body=(
                    "It's been a while since your last completed purchase. "
                    "Take a look at what's currently available at FityStores."
                ),
                campaign_type="re_engagement", products=[],
                reason=(
                    "For customers with no completed paid purchase in the configured "
                    f"{settings.re_engagement_days}-day inactivity period."
                ),
            ):
                created["re_engagement"] += 1

    digest_slot_enabled = bool(
        settings and settings.product_digest_enabled
        and (
            current_app.config.get("EMAIL_MARKETING_NEW_PRODUCTS_ENABLED", False)
            or current_app.config.get("EMAIL_MARKETING_OFFERS_ENABLED", False)
        )
        and EmailCampaign.query.filter_by(
            generation_key=_campaign_key("product_digest", schedule_state["daily_key"]),
        ).first()
    )
    if "daily_goodies" in schedule_state["due_types"] and not digest_slot_enabled:
        daily_key = schedule_state["daily_key"]
        if not EmailCampaign.query.filter_by(
            generation_key=_campaign_key("daily_goodies", daily_key),
        ).first():
            from app.services.marketing_automation import _choose_products
            products, intro = _choose_products(
                "daily_goodies", day_index=schedule_state["local_now"].timetuple().tm_yday,
            )
            if products and _save_generated_draft(
                admin=admin, source="daily_goodies", key_ref=daily_key,
                name=f"Daily Fity Goodies — {daily_key}",
                subject="Fity Goodies are here",
                body=intro, campaign_type="daily_goodies", products=products,
                reason="Selected from currently available products using recorded offers and activity; stock and consent are checked again before dispatch.",
            ):
                created["daily_goodies"] += 1

    weekly_key = schedule_state["weekly_key"]
    if not EmailCampaign.query.filter_by(generation_key=_campaign_key("weekly_picks", weekly_key)).first():
        # Reuse the established paid-sales/cart-add ranking. If it has no
        # evidence, choose available catalogue entries without popularity claims.
        from app.services.marketing_automation import _ranked_products
        products = [product for product in _ranked_products(10) if _available(product)]
        reason = "Selected using recorded paid completed sales and cart additions." if products else "No reliable popularity signal was available; selected currently available catalogue products."
        if not products:
            products = Product.query.filter(Product.active.is_(True)).order_by(Product.created_at.desc(), Product.id.desc()).limit(10).all()
            products = [product for product in products if _available(product)]
        if products and _save_generated_draft(
            admin=admin, source="weekly_picks", key_ref=weekly_key,
            name=f"Weekly picks — {weekly_key}", subject="This week's FityStores picks",
            body="A selection of currently available products from FityStores.",
            campaign_type="weekly_picks", products=products,
            reason=reason[:255],
        ):
            created["weekly_picks"] += 1

    db.session.commit()

    from app.services.marketing_campaign_auto_schedule import auto_schedule_generated_campaigns
    auto_schedule = auto_schedule_generated_campaigns(now=now)

    return {"status": "prepared", "created": sum(created.values()), **created,
            "auto_schedule": auto_schedule}
