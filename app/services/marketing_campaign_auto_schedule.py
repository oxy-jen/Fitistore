"""Schedule generated marketing campaigns behind explicit administrator settings."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from flask import current_app

from app.extensions import db
from app.models import EmailCampaign, MarketingAutomationSettings

AUTO_TYPES = ("abandoned_cart",)
RECURRING_TYPES = ("re_engagement", "product_digest", "daily_goodies", "weekly_picks")


def cancel_automated_campaigns(campaign_types, *, keep_generation_keys=None) -> dict[str, int]:
    """Cancel scheduled recurring campaigns that an administrator has paused."""
    from app.services.marketing_campaigns import set_campaign_status

    types = tuple(campaign_types)
    if not types:
        return {"cancelled": 0, "in_progress": 0}
    keep_generation_keys = keep_generation_keys or {}
    cancelled = in_progress = 0
    campaigns = EmailCampaign.query.filter(
        EmailCampaign.status.in_(("scheduled", "paused")),
        EmailCampaign.campaign_type.in_(types),
        EmailCampaign.generation_key.like("prepare:%"),
    ).order_by(EmailCampaign.id).all()

    for campaign in campaigns:
        try:
            reference = json.loads(campaign.generation_reference or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(reference, dict) or reference.get("automated_recurring") is not True:
            continue
        if campaign.generation_key == keep_generation_keys.get(campaign.campaign_type):
            continue
        try:
            set_campaign_status(campaign, "cancel")
            cancelled += 1
        except ValueError:
            in_progress += 1
            current_app.logger.info(
                "automated_marketing_campaign_not_cancelled campaign_id=%s type=%s",
                campaign.id, campaign.campaign_type,
            )
    db.session.flush()
    return {"cancelled": cancelled, "in_progress": in_progress}


def auto_schedule_generated_campaigns(*, now: datetime, limit_per_type: int = 100) -> dict:
    """Schedule recurring automation and enabled cart reminders.

    Product arrivals and offers are sent together in the admin-scheduled daily
    digest instead of scheduling one campaign per product. Cart reminders use
    their dedicated admin setting.
    """
    from app.services.marketing_automation import automation_schedule_state
    from app.services.marketing_campaigns import (
        audience_snapshot, campaign_product_ids, campaign_type_enabled,
        schedule_campaign, validate_campaign_content,
    )

    settings = db.session.get(MarketingAutomationSettings, 1)
    schedule_state = automation_schedule_state(settings, now)
    if not current_app.config.get("EMAIL_MARKETING_QUEUE_ENABLED", False):
        cancelled = cancel_automated_campaigns(RECURRING_TYPES)
        db.session.commit()
        return {"status": "queue_disabled", "scheduled": 0, "skipped": 0, **cancelled}

    keep_keys = {}
    if settings and settings.enabled:
        if settings.daily_goodies_enabled and "daily_goodies" in schedule_state["due_types"]:
            keep_keys["daily_goodies"] = f"prepare:daily_goodies:{schedule_state['daily_key']}"
        if settings.weekly_picks_enabled and "weekly_picks" in schedule_state["due_types"]:
            keep_keys["weekly_picks"] = f"prepare:weekly_picks:{schedule_state['weekly_key']}"
        if settings.product_digest_enabled and "product_digest" in schedule_state["due_types"]:
            keep_keys["product_digest"] = f"prepare:product_digest:{schedule_state['daily_key']}"
        if settings.re_engagement_enabled and "re_engagement" in schedule_state["due_types"]:
            keep_keys["re_engagement"] = f"prepare:re_engagement:{schedule_state['daily_key']}"
    cancelled = cancel_automated_campaigns(RECURRING_TYPES, keep_generation_keys=keep_keys)

    scheduled = skipped = 0
    product_digest_scheduled = False
    scheduled_for = now + timedelta(minutes=5)
    recurring_scheduled_for = now
    for campaign_type in RECURRING_TYPES:
        if campaign_type == "daily_goodies" and product_digest_scheduled:
            continue
        if (not settings or not settings.enabled
                or campaign_type not in schedule_state["due_types"]
                or not campaign_type_enabled(campaign_type)):
            continue
        generation_key = keep_keys.get(campaign_type)
        if not generation_key:
            continue
        campaign = EmailCampaign.query.filter_by(
            status="draft", generation_key=generation_key,
        ).first()
        if not campaign:
            continue
        try:
            product_ids = campaign_product_ids(campaign.product_ids_json or "[]")
            validate_campaign_content(
                name=campaign.name, subject=campaign.subject, body=campaign.body,
                campaign_type=campaign.campaign_type, product_ids=product_ids,
                require_products=campaign_type != "re_engagement",
            )
            _, eligible, _ = audience_snapshot(
                campaign, recurring_scheduled_for,
            )
            if not eligible:
                skipped += 1
                continue
            with db.session.begin_nested():
                campaign.previewed_at = now
                reference = {
                    "automated_recurring": True,
                    "period_key": generation_key.rsplit(":", 1)[-1],
                }
                try:
                    generated_reference = json.loads(campaign.generation_reference or "{}")
                except (TypeError, ValueError):
                    generated_reference = {}
                if isinstance(generated_reference, dict):
                    for field in ("new_arrival_product_ids", "offer_product_ids"):
                        if field in generated_reference:
                            reference[field] = generated_reference[field]
                campaign.generation_reference = json.dumps(reference, separators=(",", ":"))
                schedule_campaign(
                    campaign, recurring_scheduled_for,
                    confirmed_count=f"SCHEDULE {len(eligible)}",
                )
            scheduled += 1
            if campaign_type == "product_digest":
                product_digest_scheduled = True
        except ValueError as exc:
            skipped += 1
            current_app.logger.info(
                "generated_marketing_campaign_not_scheduled campaign_id=%s type=%s reason=%s",
                campaign.id, campaign_type, str(exc)[:180],
            )

    if current_app.config.get("EMAIL_MARKETING_AUTO_SCHEDULE_GENERATED_ENABLED", False) or (
        settings and settings.enabled and settings.abandoned_cart_enabled
    ):
        for campaign_type in AUTO_TYPES:
            if campaign_type == "abandoned_cart":
                if not settings or not settings.enabled or not settings.abandoned_cart_enabled:
                    continue
            elif not current_app.config.get("EMAIL_MARKETING_AUTO_SCHEDULE_GENERATED_ENABLED", False):
                continue
            if not campaign_type_enabled(campaign_type):
                continue
            candidates = EmailCampaign.query.filter(
                EmailCampaign.status == "draft",
                EmailCampaign.generation_key.like("prepare:%"),
                EmailCampaign.campaign_type == campaign_type,
            ).order_by(EmailCampaign.created_at, EmailCampaign.id).limit(
                max(1, min(100, limit_per_type)),
            ).all()
            for campaign in candidates:
                try:
                    product_ids = campaign_product_ids(campaign.product_ids_json or "[]")
                    validate_campaign_content(
                        name=campaign.name, subject=campaign.subject, body=campaign.body,
                        campaign_type=campaign.campaign_type,
                        product_ids=product_ids,
                        require_products=campaign_type in {"new_product", "special_offer"},
                    )
                    _, eligible, _ = audience_snapshot(campaign, scheduled_for)
                    if not eligible:
                        skipped += 1
                        continue
                    with db.session.begin_nested():
                        campaign.previewed_at = now
                        if campaign_type == "abandoned_cart":
                            try:
                                reference = json.loads(campaign.generation_reference or "{}")
                            except (TypeError, ValueError):
                                reference = {}
                            if not isinstance(reference, dict):
                                raise ValueError("Generated cart draft has invalid source metadata.")
                            reference["automated_recurring"] = True
                            campaign.generation_reference = json.dumps(
                                reference, separators=(",", ":"),
                            )
                        schedule_campaign(
                            campaign, scheduled_for,
                            confirmed_count=f"SCHEDULE {len(eligible)}",
                        )
                    scheduled += 1
                    break
                except ValueError as exc:
                    skipped += 1
                    current_app.logger.info(
                        "generated_marketing_campaign_not_scheduled campaign_id=%s type=%s reason=%s",
                        campaign.id, campaign_type, str(exc)[:180],
                    )
    db.session.commit()
    status = "processed" if settings and settings.enabled else "paused"
    return {"status": status, "scheduled": scheduled, "skipped": skipped, **cancelled}
