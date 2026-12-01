from datetime import datetime, timedelta, timezone
import json

from test_app import app, app_context
from app.extensions import db
from app.models import (
    CustomerAccount, CustomerCart, CustomerOrderLink, EmailCampaign, EmailCampaignRecipient,
    EmailMessage, MarketingAutomationSettings, Order, OrderItem, Product,
)


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _eligible_account(email):
    now = _now()
    account = CustomerAccount(
        email=email, display_name="Campaign recipient", active=True,
        email_verified_at=now, marketing_status="subscribed",
        marketing_consent_at=now, created_at=now,
    )
    db.session.add(account)
    db.session.flush()
    return account


def test_preparation_gate_defaults_closed_and_writes_no_campaigns(app, app_context):
    from app.services.marketing_campaign_preparation import prepare_marketing_campaign_drafts

    app.config["EMAIL_MARKETING_PREPARATION_ENABLED"] = False
    before = EmailCampaign.query.count()
    result = prepare_marketing_campaign_drafts()

    assert result["status"] == "disabled"
    assert result["created"] == 0
    assert EmailCampaign.query.count() == before
    assert EmailMessage.query.count() == 0


def test_new_arrival_drafts_use_real_product_data_and_are_idempotent(app, app_context):
    from app.services.marketing_campaign_preparation import prepare_marketing_campaign_drafts

    now = _now()
    Product.query.update({Product.created_at: now - timedelta(days=40)})
    product = Product.query.filter_by(slug="plain-socks").one()
    product.created_at = now - timedelta(days=1)
    app.config.update(EMAIL_MARKETING_PREPARATION_ENABLED=True,
                      EMAIL_MARKETING_NEW_ARRIVAL_LOOKBACK_DAYS=7,
                      EMAIL_MARKETING_QUEUE_ENABLED=False)
    db.session.commit()

    first = prepare_marketing_campaign_drafts(now=now)
    second = prepare_marketing_campaign_drafts(now=now + timedelta(minutes=15))
    campaign = EmailCampaign.query.filter_by(generation_key=f"prepare:new_arrival:product:{product.id}").one()

    assert first["new_arrivals"] == 1
    assert second["new_arrivals"] == 0
    assert campaign.product_ids_json == json.dumps([product.id])
    assert product.name in campaign.subject and product.description in campaign.body
    assert campaign.status == "draft" and campaign.approved_at is None and campaign.scheduled_for is None
    assert EmailMessage.query.filter_by(campaign_id=campaign.id).count() == 0


def test_unavailable_new_arrival_is_not_prepared(app, app_context):
    from app.services.marketing_campaign_preparation import prepare_marketing_campaign_drafts

    now = _now()
    Product.query.update({Product.created_at: now - timedelta(days=1)})
    product = Product.query.filter_by(slug="plain-socks").one()
    product.stock_quantity = 0
    app.config["EMAIL_MARKETING_PREPARATION_ENABLED"] = True
    db.session.commit()

    result = prepare_marketing_campaign_drafts(now=now)
    assert EmailCampaign.query.filter_by(generation_key=f"prepare:new_arrival:product:{product.id}").first() is None


def test_weekly_pick_is_unique_and_uses_non_popularity_copy_without_signals(app, app_context):
    from app.services.marketing_campaign_preparation import prepare_marketing_campaign_drafts
    from app.services.marketing_automation import automation_schedule_state

    now = _now()
    app.config["EMAIL_MARKETING_PREPARATION_ENABLED"] = True
    db.session.commit()
    first = prepare_marketing_campaign_drafts(now=now)
    second = prepare_marketing_campaign_drafts(now=now + timedelta(days=1))
    week = automation_schedule_state(None, now)["weekly_key"]
    campaign = EmailCampaign.query.filter_by(
        generation_key=f"prepare:weekly_picks:{week}"
    ).one()

    assert first["weekly_picks"] == 1
    assert second["weekly_picks"] == 0
    assert campaign.status == "draft" and campaign.approved_at is None
    assert "popular" not in campaign.body.lower() and "most added" not in campaign.body.lower()


def test_daily_goodies_are_generated_once_after_configured_local_hour(app, app_context):
    from app.services.marketing_campaign_preparation import prepare_marketing_campaign_drafts

    account = _eligible_account("daily-auto@example.test")
    settings = MarketingAutomationSettings(
        id=1, enabled=True, daily_goodies_enabled=True, daily_goodies_hour=9,
        weekly_picks_enabled=False, weekly_picks_weekday=0, weekly_picks_hour=10,
        timezone_name="Africa/Nairobi",
    )
    db.session.add(settings)
    app.config.update(
        EMAIL_MARKETING_PREPARATION_ENABLED=True,
        EMAIL_MARKETING_QUEUE_ENABLED=True,
        EMAIL_MARKETING_DAILY_GOODIES_ENABLED=True,
        EMAIL_MARKETING_WEEKLY_PICKS_ENABLED=False,
        EMAIL_MARKETING_NEW_PRODUCTS_ENABLED=False,
        EMAIL_MARKETING_OFFERS_ENABLED=False,
        EMAIL_MARKETING_ABANDONED_CART_ENABLED=False,
    )
    db.session.commit()

    now = datetime(2026, 12, 1, 6, 0)
    first = prepare_marketing_campaign_drafts(now=now)
    second = prepare_marketing_campaign_drafts(now=now + timedelta(minutes=10))
    campaign = EmailCampaign.query.filter_by(
        generation_key="prepare:daily_goodies:2026-12-01",
    ).one()
    recipient = EmailCampaignRecipient.query.filter_by(campaign_id=campaign.id).one()
    message = db.session.get(EmailMessage, recipient.message_id)

    assert first["daily_goodies"] == 1
    assert second["daily_goodies"] == 0
    assert campaign.campaign_type == "daily_goodies"
    assert first["auto_schedule"]["scheduled"] == 1
    assert second["auto_schedule"]["scheduled"] == 0
    assert campaign.status == "scheduled"
    assert recipient.account_id == account.id
    assert message is not None and message.status == "queued"


def test_weekly_picks_schedule_only_once_when_admin_schedule_is_due(app, app_context):
    from app.services.marketing_campaign_preparation import prepare_marketing_campaign_drafts

    account = _eligible_account("weekly-auto@example.test")
    db.session.add(MarketingAutomationSettings(
        id=1, enabled=True, daily_goodies_enabled=False, daily_goodies_hour=9,
        weekly_picks_enabled=True, weekly_picks_weekday=1, weekly_picks_hour=10,
        timezone_name="Africa/Nairobi",
    ))
    app.config.update(
        EMAIL_MARKETING_PREPARATION_ENABLED=True,
        EMAIL_MARKETING_QUEUE_ENABLED=True,
        EMAIL_MARKETING_AUTO_SCHEDULE_GENERATED_ENABLED=False,
        EMAIL_MARKETING_WEEKLY_PICKS_ENABLED=True,
        EMAIL_MARKETING_DAILY_GOODIES_ENABLED=True,
        EMAIL_MARKETING_NEW_PRODUCTS_ENABLED=False,
        EMAIL_MARKETING_OFFERS_ENABLED=False,
        EMAIL_MARKETING_ABANDONED_CART_ENABLED=False,
    )
    db.session.commit()

    now = datetime(2026, 12, 1, 7, 0)
    first = prepare_marketing_campaign_drafts(now=now)
    second = prepare_marketing_campaign_drafts(now=now + timedelta(minutes=10))
    campaign = EmailCampaign.query.filter_by(
        generation_key="prepare:weekly_picks:2026-W49",
    ).one()
    recipient = EmailCampaignRecipient.query.filter_by(campaign_id=campaign.id).one()
    message = db.session.get(EmailMessage, recipient.message_id)

    assert first["auto_schedule"]["scheduled"] == 1
    assert second["auto_schedule"]["scheduled"] == 0
    assert campaign.status == "scheduled"
    assert campaign.generation_reference == '{"automated_recurring":true,"period_key":"2026-W49"}'
    assert recipient.account_id == account.id
    assert message is not None and message.status == "queued"


def test_abandoned_cart_draft_requires_idle_eligible_cart_and_targets_one_episode(app, app_context):
    from app.services.marketing_campaign_preparation import prepare_marketing_campaign_drafts
    from app.services.marketing_campaigns import audience_snapshot

    now = _now()
    account = _eligible_account("idle-cart@example.test")
    cart = CustomerCart(
        account_id=account.id, items_json='[{"product_id":1,"quantity":1}]',
        episode_key="episode-one", updated_at=now - timedelta(hours=4),
    )
    db.session.add(cart)
    app.config.update(EMAIL_MARKETING_PREPARATION_ENABLED=True,
                      EMAIL_MARKETING_ABANDONED_CART_IDLE_MINUTES=180)
    db.session.commit()

    result = prepare_marketing_campaign_drafts(now=now)
    draft = EmailCampaign.query.filter_by(generation_source="abandoned_cart").one()
    accounts, eligible, _exclusions = audience_snapshot(draft, now)

    assert result["abandoned_carts"] == 1
    assert [row.id for row in accounts] == [account.id]
    assert [row.id for row in eligible] == [account.id]
    assert "idle-cart@example.test" not in (draft.body + draft.subject + (draft.generation_reason or ""))
    assert EmailMessage.query.filter_by(campaign_id=draft.id).count() == 0


def test_enabled_abandoned_cart_automation_schedules_and_dispatches(app, app_context, monkeypatch):
    from app.services import customer_mail
    from app.services.marketing_campaign_preparation import prepare_marketing_campaign_drafts

    now = _now()
    account = _eligible_account("automatic-cart@example.test")
    cart = CustomerCart(
        account_id=account.id, items_json='[{"product_id":1,"quantity":1}]',
        episode_key="automatic-cart-episode", updated_at=now - timedelta(hours=4),
    )
    db.session.add(cart)
    db.session.add(MarketingAutomationSettings(
        id=1, enabled=True, daily_goodies_enabled=False, daily_goodies_hour=9,
        weekly_picks_enabled=False, weekly_picks_weekday=0, weekly_picks_hour=10,
        abandoned_cart_enabled=True, abandoned_cart_minutes=180,
        timezone_name="Africa/Nairobi",
    ))
    app.config.update(
        EMAIL_MARKETING_PREPARATION_ENABLED=True,
        EMAIL_MARKETING_AUTO_SCHEDULE_GENERATED_ENABLED=False,
        EMAIL_MARKETING_QUEUE_ENABLED=True,
        EMAIL_MARKETING_ABANDONED_CART_ENABLED=True,
        EMAIL_MARKETING_NEW_PRODUCTS_ENABLED=False,
        EMAIL_MARKETING_OFFERS_ENABLED=False,
        EMAIL_MARKETING_DAILY_GOODIES_ENABLED=False,
        EMAIL_MARKETING_WEEKLY_PICKS_ENABLED=False,
    )
    db.session.commit()

    first = prepare_marketing_campaign_drafts(now=now)
    second = prepare_marketing_campaign_drafts(now=now + timedelta(minutes=10))
    campaign = EmailCampaign.query.filter_by(generation_source="abandoned_cart").one()
    recipient = EmailCampaignRecipient.query.filter_by(campaign_id=campaign.id).one()
    message = db.session.get(EmailMessage, recipient.message_id)

    assert first["abandoned_carts"] == 1
    assert first["auto_schedule"]["scheduled"] == 1
    assert second["auto_schedule"]["scheduled"] == 0
    assert campaign.status == "scheduled"
    assert campaign.scheduled_for == now + timedelta(minutes=5)
    reference = json.loads(campaign.generation_reference)
    assert reference == {
        "cart_id": cart.id, "episode_key": "automatic-cart-episode",
        "automated_recurring": True,
    }
    assert recipient.account_id == account.id and recipient.status == "queued"
    assert message is not None and message.status == "queued"
    campaign.scheduled_for = _now() - timedelta(minutes=1)
    message.next_attempt_at = campaign.scheduled_for
    db.session.commit()

    delivered = []
    monkeypatch.setattr(customer_mail, "mail_configuration_status", lambda: (True, "configured"))
    monkeypatch.setattr(
        customer_mail, "_send_brevo",
        lambda *args: delivered.append(args) or "cart-reminder-provider-id",
    )
    result = customer_mail.process_marketing_email_queue(
        now=_now(), confirmation="RUN MARKETING EMAIL QUEUE",
    )

    db.session.refresh(message)
    db.session.refresh(campaign)
    db.session.refresh(cart)
    assert result["sent"] == 1
    assert len(delivered) == 1 and delivered[0][0] == account.email
    assert message.status == "sent" and campaign.status == "sent"
    assert cart.reminder_sent_at is not None


def test_recent_cart_and_terminal_order_are_excluded(app, app_context):
    from app.services.marketing_campaign_preparation import cart_is_preparable

    now = _now()
    recent_account = _eligible_account("recent-cart@example.test")
    recent = CustomerCart(account_id=recent_account.id,
                          items_json='[{"product_id":1,"quantity":1}]',
                          episode_key="recent", updated_at=now - timedelta(minutes=10))
    account = _eligible_account("ordered-cart@example.test")
    old_cart = CustomerCart(account_id=account.id,
                            items_json='[{"product_id":1,"quantity":1}]',
                            episode_key="ordered", updated_at=now - timedelta(hours=4))
    order = Order(reference="PREP-ORDER-1", fulfilment_method="Collection",
                  status="Completed", payment_status="Paid", created_at=now - timedelta(hours=1))
    db.session.add_all([recent, old_cart, order])
    db.session.flush()
    db.session.add_all([
        CustomerOrderLink(account_id=account.id, order_id=order.id),
        OrderItem(order_id=order.id, product_id=1, product_name="Plain Socks", quantity=1),
    ])
    db.session.commit()

    assert cart_is_preparable(recent, now)[0] is False
    assert cart_is_preparable(old_cart, now)[:2] == (False, "terminal_order_exists")


def test_cart_idle_threshold_uses_admin_setting(app, app_context):
    from app.services.marketing_campaign_preparation import cart_is_preparable

    now = _now()
    account = _eligible_account("cart-threshold@example.test")
    db.session.add(MarketingAutomationSettings(
        id=1, enabled=True, daily_goodies_enabled=False, daily_goodies_hour=9,
        weekly_picks_enabled=False, weekly_picks_weekday=0, weekly_picks_hour=10,
        abandoned_cart_enabled=True, abandoned_cart_minutes=120,
        timezone_name="Africa/Nairobi",
    ))
    recent = CustomerCart(
        account_id=account.id, items_json='[{"product_id":1,"quantity":1}]',
        episode_key="recent-threshold", updated_at=now - timedelta(minutes=90),
    )
    idle = CustomerCart(
        account_id=_eligible_account("cart-threshold-idle@example.test").id,
        items_json='[{"product_id":1,"quantity":1}]',
        episode_key="idle-threshold", updated_at=now - timedelta(minutes=130),
    )
    db.session.add_all([recent, idle])
    db.session.commit()

    assert cart_is_preparable(recent, now)[0] is False
    assert cart_is_preparable(idle, now)[0] is True


def test_special_offer_generation_uses_real_price_markdown(app, app_context):
    from app.services.marketing_campaign_preparation import prepare_marketing_campaign_drafts

    product = Product.query.filter_by(slug="plain-socks").one()
    product.price_cents = 4000
    product.previous_price_cents = 5000
    app.config["EMAIL_MARKETING_PREPARATION_ENABLED"] = True
    db.session.commit()

    result = prepare_marketing_campaign_drafts(now=_now())
    offer = EmailCampaign.query.filter_by(
        generation_key=f"prepare:special_offer:product:{product.id}"
    ).one()

    assert result["special_offers"] == 1
    assert offer.campaign_type == "special_offer"
    assert offer.status == "draft"
    assert "reduced price" in offer.body
    assert EmailMessage.query.filter_by(campaign_id=offer.id).count() == 0


def test_individual_product_campaigns_remain_drafts_for_the_daily_digest(app, app_context):
    from app.services.marketing_campaign_preparation import prepare_marketing_campaign_drafts

    now = _now()
    account = _eligible_account("auto-schedule@example.test")
    product = Product.query.filter_by(slug="plain-socks").one()
    product.created_at = now - timedelta(days=1)
    app.config.update(
        EMAIL_MARKETING_PREPARATION_ENABLED=True,
        EMAIL_MARKETING_AUTO_SCHEDULE_GENERATED_ENABLED=True,
        EMAIL_MARKETING_QUEUE_ENABLED=True,
        EMAIL_MARKETING_NEW_PRODUCTS_ENABLED=True,
        EMAIL_MARKETING_OFFERS_ENABLED=False,
        EMAIL_MARKETING_WEEKLY_PICKS_ENABLED=False,
        EMAIL_MARKETING_ABANDONED_CART_ENABLED=False,
    )
    db.session.commit()

    result = prepare_marketing_campaign_drafts(now=now)
    campaign = EmailCampaign.query.filter_by(
        generation_key=f"prepare:new_arrival:product:{product.id}"
    ).one()
    recipient = EmailCampaignRecipient.query.filter_by(campaign_id=campaign.id).first()

    assert result["auto_schedule"]["scheduled"] == 0
    assert campaign.status == "draft"
    assert campaign.previewed_at is None
    assert campaign.approved_at is None
    assert campaign.scheduled_for is None
    assert recipient is None
    assert EmailMessage.query.filter_by(campaign_id=campaign.id).count() == 0


def test_daily_product_digest_combines_new_arrivals_and_current_offers_once(
    app, app_context,
):
    from app.services.marketing_campaign_preparation import prepare_marketing_campaign_drafts

    now = _now().replace(minute=0, second=0, microsecond=0)
    account = _eligible_account("daily-digest@example.test")
    account.created_at = now - timedelta(days=120)
    account.email_verified_at = now - timedelta(days=120)
    account.marketing_consent_at = now - timedelta(days=120)
    new_product = Product.query.filter_by(slug="unpriced-cap").one()
    new_product.created_at = now - timedelta(days=1)
    offer_product = Product.query.filter_by(slug="plain-socks").one()
    offer_product.created_at = now - timedelta(days=40)
    settings = MarketingAutomationSettings(
        id=1, enabled=True, daily_goodies_enabled=False,
        daily_goodies_hour=(now.hour + 3) % 24,
        weekly_picks_enabled=False, weekly_picks_weekday=0, weekly_picks_hour=10,
        product_digest_enabled=True, re_engagement_enabled=False,
        timezone_name="Africa/Nairobi",
    )
    db.session.add(settings)
    app.config.update(
        EMAIL_MARKETING_PREPARATION_ENABLED=True,
        EMAIL_MARKETING_AUTO_SCHEDULE_GENERATED_ENABLED=False,
        EMAIL_MARKETING_QUEUE_ENABLED=True,
        EMAIL_MARKETING_NEW_PRODUCTS_ENABLED=True,
        EMAIL_MARKETING_OFFERS_ENABLED=True,
        EMAIL_MARKETING_DAILY_GOODIES_ENABLED=False,
        EMAIL_MARKETING_WEEKLY_PICKS_ENABLED=False,
        EMAIL_MARKETING_ABANDONED_CART_ENABLED=False,
    )
    db.session.commit()

    first = prepare_marketing_campaign_drafts(now=now)
    second = prepare_marketing_campaign_drafts(now=now + timedelta(minutes=10))
    campaign = EmailCampaign.query.filter_by(
        generation_key=f"prepare:product_digest:{now.date().isoformat()}",
    ).one()
    recipient = EmailCampaignRecipient.query.filter_by(campaign_id=campaign.id).one()
    message = db.session.get(EmailMessage, recipient.message_id)
    reference = json.loads(campaign.generation_reference)

    assert first["product_digest"] == 1
    assert second["product_digest"] == 0
    assert campaign.campaign_type == "product_digest"
    assert {new_product.id, offer_product.id} <= set(
        json.loads(campaign.product_ids_json),
    )
    assert reference["new_arrival_product_ids"] == [new_product.id]
    assert reference["offer_product_ids"] == [offer_product.id]
    assert campaign.status == "scheduled"
    assert first["auto_schedule"]["scheduled"] == 1
    assert recipient.account_id == account.id and recipient.status == "queued"
    assert message is not None and message.kind == "marketing_campaign"
    assert EmailCampaign.query.filter_by(
        generation_key=f"prepare:product_digest:{now.date().isoformat()}",
    ).count() == 1


def test_reengagement_only_schedules_customers_inactive_for_configured_period(
    app, app_context, monkeypatch,
):
    from app.services import customer_mail
    from app.services.marketing_campaign_preparation import prepare_marketing_campaign_drafts
    from app.services.marketing_campaigns import re_engagement_account_is_eligible

    now = _now().replace(minute=0, second=0, microsecond=0)
    old_account = _eligible_account("reengagement-old@example.test")
    old_account.created_at = now - timedelta(days=120)
    old_account.email_verified_at = now - timedelta(days=120)
    old_account.marketing_consent_at = now - timedelta(days=120)
    recent_account = _eligible_account("reengagement-recent@example.test")
    recent_account.created_at = now - timedelta(days=30)
    recent_account.email_verified_at = now - timedelta(days=30)
    recent_account.marketing_consent_at = now - timedelta(days=30)
    db.session.add(MarketingAutomationSettings(
        id=1, enabled=True, daily_goodies_enabled=False,
        daily_goodies_hour=(now.hour + 3) % 24,
        weekly_picks_enabled=False, weekly_picks_weekday=0, weekly_picks_hour=10,
        product_digest_enabled=False, re_engagement_enabled=True,
        re_engagement_days=90, timezone_name="Africa/Nairobi",
    ))
    app.config.update(
        EMAIL_MARKETING_PREPARATION_ENABLED=True,
        EMAIL_MARKETING_QUEUE_ENABLED=True,
        EMAIL_MARKETING_REENGAGEMENT_ENABLED=True,
        EMAIL_MARKETING_NEW_PRODUCTS_ENABLED=False,
        EMAIL_MARKETING_OFFERS_ENABLED=False,
        EMAIL_MARKETING_DAILY_GOODIES_ENABLED=False,
        EMAIL_MARKETING_WEEKLY_PICKS_ENABLED=False,
        EMAIL_MARKETING_ABANDONED_CART_ENABLED=False,
    )
    db.session.commit()

    first = prepare_marketing_campaign_drafts(now=now)
    second = prepare_marketing_campaign_drafts(now=now + timedelta(minutes=10))
    campaign = EmailCampaign.query.filter_by(
        generation_key=f"prepare:re_engagement:{now.date().isoformat()}",
    ).one()
    recipient = EmailCampaignRecipient.query.filter_by(campaign_id=campaign.id).one()
    message = db.session.get(EmailMessage, recipient.message_id)

    assert first["re_engagement"] == 1
    assert second["re_engagement"] == 0
    assert campaign.status == "scheduled"
    assert recipient.account_id == old_account.id
    assert recipient.account_id != recent_account.id
    assert EmailCampaignRecipient.query.filter_by(campaign_id=campaign.id).count() == 1
    monkeypatch.setattr(customer_mail, "mail_configuration_status", lambda: (True, "configured"))
    delivered = []
    monkeypatch.setattr(
        customer_mail, "_send_brevo",
        lambda *args: delivered.append(args) or "reengagement-provider-id",
    )
    dispatch = customer_mail.process_marketing_email_queue(
        now=_now(), confirmation="RUN MARKETING EMAIL QUEUE",
    )
    db.session.refresh(message)

    assert dispatch["sent"] == 1
    assert message.status == "sent"
    assert delivered and delivered[0][0] == old_account.email
    assert re_engagement_account_is_eligible(
        db.session, old_account.id, now, 90,
    ) is False
