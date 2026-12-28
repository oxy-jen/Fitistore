import ipaddress
import math
import csv
import io
import json
import zipfile
from datetime import datetime, timedelta, timezone
import re
import socket
import urllib.request
from secrets import token_urlsafe
from uuid import UUID, uuid4
import hashlib
from pathlib import Path
from urllib.parse import unquote, urlparse
from flask import Blueprint, Response, current_app, flash, jsonify, redirect, render_template, request, send_file, send_from_directory, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload
from werkzeug.security import check_password_hash
from werkzeug.utils import secure_filename
from app.extensions import db
from app.models import AdminUser, CustomerAccount, CustomerCart, CustomerOrderLink, Category, CategoryThumbnail, HomeCategoryCard, HomeCategoryCustomCard, Expense, FinancialAuditEvent, InventoryMovement, LoyaltyTransaction, MambaCollection, MambaCollectionItem, Order, OrderItem, OrderLocationUpdate, OrderStatusHistory, PaymentAttempt, PaymentTransaction, Product, ProductContentSection, ProductDetails, ProductEnquiry, ProductImage, ProductSuggestion, ProductVariant, ProductVariantDetails, RefundRequest, RestockAlert, Review, ShopSettings, CustomerConsentEvent, CustomerToken, EmailCampaign, EmailCampaignRecipient, EmailDeliveryAttempt, EmailDeliveryInvestigation, EmailDeliveryInvestigationEvent, EmailDraft, EmailMessage, EmailTemplate, EmailWorkerRun, MarketingAutomationSettings, MarketingSuppressionCase, MarketingSuppressionEvent, EmailLegacyPayloadReviewEvent
from app.services.mamba_collection import MAMBA_CATEGORY_NAMES, mamba_collection_schema_ready
from app.services.category_thumbnails import CATEGORY_GROUPS, CATEGORY_GROUPS_BY_KEY, category_group_key, category_thumbnails_schema_ready
from app.services.home_category_cards import (
    HOME_CATEGORY_CARD_IMAGE_OFFSET_X_MAX,
    HOME_CATEGORY_CARD_IMAGE_OFFSET_Y_MAX,
    HOME_CATEGORY_CARD_IMAGE_SCALE_DEFAULT,
    HOME_CATEGORY_CARD_IMAGE_SCALE_MAX,
    HOME_CATEGORY_CARD_IMAGE_SCALE_MIN,
    get_home_category_cards,
    home_category_card_schema_ready,
)
from app.services.formatting import parse_money
from app.services.inventory import InventoryError, adjust_stock, adjust_variant_stock, low_stock_products
from app.services.orders import FULFILMENT_STATUSES, PAYMENT_STATUSES, allowed_order_statuses, award_loyalty_for_order, handle_order_payment_status_change, order_progress_steps, order_refunded_cents, refundable_cents, sales_summary, update_order_status
from app.services.product_images import ImageStorageError, cloudinary_configured, cloudinary_public_id, delete_cloudinary_asset, image_content_hash, legacy_local_image_path, product_image_content_hash, upload_image_bytes
from app.services.product_content import product_details_schema_ready, sanitize_product_html
from app.services.product_skus import product_sku, variant_sku

admin_bp = Blueprint("admin", __name__, template_folder="../templates/admin")
from app.admin.media_showcases import register_media_showcase_routes
register_media_showcase_routes(admin_bp)
from app.admin.upcoming_products import register_upcoming_product_routes
register_upcoming_product_routes(admin_bp)


def model_schema_ready(model, inspector=None):
    """Return whether a model's full mapped table is available for ORM use."""
    return not model_schema_missing(model, inspector)


def model_schema_missing(model, inspector=None):
    """Return the concrete missing table or columns needed by an ORM model."""
    if inspector is None:
        from sqlalchemy import inspect
        inspector = inspect(db.engine)
    table_name = model.__tablename__
    if not inspector.has_table(table_name):
        return [f"{table_name} table"]
    actual_columns = {column["name"] for column in inspector.get_columns(table_name)}
    expected_columns = {column.name for column in model.__table__.columns}
    return [f"{table_name}.{name}" for name in sorted(expected_columns - actual_columns)]


@admin_bp.route("/notifications", methods=["GET", "POST"])
@login_required
def customer_notifications():
    from app.services.customer_notifications import (
        CustomerNotificationSchemaError,
        send_admin_broadcast,
    )

    schema_ready = current_app.extensions.get("customer_notification_schema_ready") is not False
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        message = request.form.get("message", "").strip()
        target_url = request.form.get("target_url", "").strip() or None
        if not title or len(title) > 180 or not message or len(message) > 4000:
            flash("Enter a title (up to 180 characters) and message (up to 4,000 characters).", "error")
        elif not schema_ready:
            flash("Notifications are unavailable until their database migration succeeds.", "error")
        else:
            try:
                recipients = send_admin_broadcast(title, message, target_url)
                db.session.add(FinancialAuditEvent(
                    admin=current_user,
                    event_type="customer_notification_broadcast",
                    entity_type="CustomerNotification",
                    note=f"{recipients} active accounts; {title[:120]}",
                ))
                db.session.commit()
            except ValueError as exc:
                db.session.rollback()
                flash(str(exc), "error")
            except (CustomerNotificationSchemaError, SQLAlchemyError) as exc:
                db.session.rollback()
                current_app.logger.error(
                    "customer_notification_broadcast_failed error_type=%s",
                    type(exc).__name__,
                )
                flash("The notification could not be sent. No customer accounts were changed.", "error")
            else:
                flash(f"Notification sent to {recipients} active customer account(s).", "success")
                return redirect(url_for("admin.customer_notifications"))

    active_customer_count = CustomerAccount.query.filter_by(active=True).count()
    return render_template(
        "admin/customer_notifications.html",
        title="Customer notifications",
        schema_ready=schema_ready,
        active_customer_count=active_customer_count,
    )


@admin_bp.route("/email")
@login_required
def email_center():
    from app.services.customer_mail import mail_configuration_status
    from sqlalchemy import inspect
    search = request.args.get("q", "").strip()[:120]
    inspector = inspect(db.engine)
    if not model_schema_ready(CustomerAccount, inspector):
        flash("Customer email is unavailable because the customer account table is not present in this database.", "warning")
        return render_template("admin/email_unavailable.html", title="Customer email")
    eligible_candidate_query = CustomerAccount.query.filter_by(active=True, marketing_status="subscribed").filter(
        CustomerAccount.email_verified_at.is_not(None),
        CustomerAccount.marketing_withdrawn_at.is_(None),
    )
    query = eligible_candidate_query
    account_query = CustomerAccount.query.filter(
        CustomerAccount.active.is_(True),
        ~CustomerAccount.email.ilike("%@redacted.invalid"),
    )
    if search:
        term = f"%{search}%"
        query = query.filter(or_(CustomerAccount.email.ilike(term), CustomerAccount.display_name.ilike(term)))
        customer_match = or_(CustomerAccount.email.ilike(term), CustomerAccount.display_name.ilike(term))
        if model_schema_ready(CustomerOrderLink, inspector) and model_schema_ready(Order, inspector):
            account_query = account_query.outerjoin(CustomerOrderLink, CustomerOrderLink.account_id == CustomerAccount.id).outerjoin(Order, Order.id == CustomerOrderLink.order_id)
            customer_match = or_(customer_match, Order.reference.ilike(term))
        account_query = account_query.filter(customer_match)
    subscribers = query.order_by(func.coalesce(CustomerAccount.marketing_consent_at, CustomerAccount.created_at).desc()).paginate(page=max(1, request.args.get("page", 1, type=int)), per_page=25, error_out=False)
    pending_query = CustomerAccount.query.filter_by(active=True, marketing_status="pending")
    if search:
        term = f"%{search}%"
        pending_query = pending_query.filter(or_(CustomerAccount.email.ilike(term), CustomerAccount.display_name.ilike(term)))
    pending_opt_ins = pending_query.order_by(CustomerAccount.created_at.desc()).limit(100).all()
    pending_opt_in_total = pending_query.count()
    accounts = account_query.order_by(CustomerAccount.created_at.desc()).distinct().limit(100).all()
    permanently_deleted_accounts = CustomerAccount.query.filter(
        CustomerAccount.active.is_(False),
        CustomerAccount.email.ilike("%@redacted.invalid"),
    ).order_by(CustomerAccount.updated_at.desc()).limit(100).all()
    consent_events = {}
    if accounts and model_schema_ready(CustomerConsentEvent, inspector):
        for event in CustomerConsentEvent.query.filter(
            CustomerConsentEvent.account_id.in_([account.id for account in accounts])
        ).order_by(CustomerConsentEvent.created_at.desc()).all():
            consent_events.setdefault(event.account_id, []).append(event)
    order_map = {}
    if accounts and model_schema_ready(CustomerOrderLink, inspector) and model_schema_ready(Order, inspector):
        links = CustomerOrderLink.query.filter(CustomerOrderLink.account_id.in_([a.id for a in accounts])).all()
        order_map = {account.id: [] for account in accounts}
        for link in links:
            order_map.setdefault(link.account_id, []).append(link.order)
    campaigns = EmailCampaign.query.order_by(EmailCampaign.created_at.desc()).limit(25).all() if model_schema_ready(EmailCampaign, inspector) else []
    messages_available = model_schema_ready(EmailMessage, inspector)
    if messages_available:
        from app.services.customer_mail import email_queue_health
        queue_health = email_queue_health()
    else:
        queue_health = {}
    templates_available = model_schema_ready(EmailTemplate, inspector)
    email_templates = EmailTemplate.query.order_by(EmailTemplate.category, EmailTemplate.name, EmailTemplate.id).all() if templates_available else []
    promotional_templates = EmailTemplate.query.filter_by(category="promotion").order_by(EmailTemplate.updated_at.desc(), EmailTemplate.id.desc()).all() if templates_available else []
    default_promotional_template_id = promotional_templates[0].id if promotional_templates else None
    service_templates = [item for item in email_templates if item.category == "customer_service"]
    service_messages_available = messages_available and model_schema_ready(FinancialAuditEvent, inspector)
    message_search = request.args.get("message_q", "").strip()[:120]
    message_status_filter = request.args.get("message_status", "").strip().lower()
    message_query = EmailMessage.query if messages_available else None
    if message_query is not None:
        if message_search:
            message_term = f"%{message_search}%"
            message_query = message_query.filter(or_(
                EmailMessage.recipient.ilike(message_term),
                EmailMessage.subject.ilike(message_term),
                EmailMessage.failure_reason.ilike(message_term),
            ))
        if message_status_filter in {"queued", "sending", "sent", "delivered", "failed", "suppressed"}:
            message_query = message_query.filter(EmailMessage.status == message_status_filter)
        else:
            message_status_filter = ""
        message_page = message_query.order_by(EmailMessage.created_at.desc(), EmailMessage.id.desc()).paginate(
            page=max(1, request.args.get("message_page", 1, type=int)), per_page=25, error_out=False,
        )
        messages = message_page.items
    else:
        message_page = None
        messages = []
    message_status_counts = dict(
        db.session.query(EmailMessage.status, func.count(EmailMessage.id))
        .group_by(EmailMessage.status).all()
    ) if messages_available else {}
    ambiguous_message_count = EmailMessage.query.filter_by(error_category="ambiguous_outcome").count() if messages_available else 0
    products = Product.query.filter_by(active=True).order_by(Product.name).all()
    configured, note = mail_configuration_status()
    eligible_total = eligible_candidate_query.count()
    service_eligible_total = CustomerAccount.query.filter_by(active=True, marketing_status="subscribed").filter(
        CustomerAccount.email_verified_at.isnot(None),
        CustomerAccount.marketing_withdrawn_at.is_(None),
    ).count()
    suppression_schema_ready = model_schema_ready(MarketingSuppressionCase, inspector) and model_schema_ready(MarketingSuppressionEvent, inspector)
    from app.services.marketing_suppressions import active_cases_for_accounts
    suppression_cases = active_cases_for_accounts([account.id for account in accounts]) if suppression_schema_ready else {}
    suppression_events = {}
    if accounts and suppression_schema_ready:
        for event in MarketingSuppressionEvent.query.filter(
            MarketingSuppressionEvent.account_id.in_([account.id for account in accounts])
        ).order_by(MarketingSuppressionEvent.occurred_at.desc()).all():
            suppression_events.setdefault(event.account_id, []).append(event)
    investigation_schema_ready = all(model_schema_ready(model, inspector) for model in (
        EmailDeliveryAttempt, EmailDeliveryInvestigation, EmailDeliveryInvestigationEvent, EmailWorkerRun,
    ))
    investigations = []
    attempts_by_message = {}
    investigation_events_by_id = {}
    worker_health = {"workers": [], "live_count": 0, "stale_count": 0}
    if investigation_schema_ready:
        investigations = EmailDeliveryInvestigation.query.order_by(EmailDeliveryInvestigation.started_at.desc()).limit(50).all()
        investigation_ids = [item.id for item in investigations]
        if investigation_ids:
            for event in EmailDeliveryInvestigationEvent.query.filter(
                EmailDeliveryInvestigationEvent.investigation_id.in_(investigation_ids)
            ).order_by(EmailDeliveryInvestigationEvent.created_at.asc()).all():
                investigation_events_by_id.setdefault(event.investigation_id, []).append(event)
        message_ids = [item.id for item in messages if item.error_category == "ambiguous_outcome"]
        if message_ids:
            for attempt in EmailDeliveryAttempt.query.filter(EmailDeliveryAttempt.message_id.in_(message_ids)).order_by(EmailDeliveryAttempt.attempt_number.desc()).all():
                attempts_by_message.setdefault(attempt.message_id, []).append(attempt)
        from app.services.email_worker import worker_health as get_worker_health
        worker_health = get_worker_health(timeout_seconds=current_app.config.get("EMAIL_WORKER_HEARTBEAT_TIMEOUT_SECONDS", 90))
    legacy_review_schema_ready = model_schema_ready(EmailLegacyPayloadReviewEvent, inspector)
    return render_template("admin/email.html", title="Customer email", legacy_review_schema_ready=legacy_review_schema_ready, subscribers=subscribers, pending_opt_ins=pending_opt_ins, pending_opt_in_total=pending_opt_in_total, accounts=accounts, permanently_deleted_accounts=permanently_deleted_accounts, order_map=order_map, consent_events=consent_events, campaigns=campaigns, messages=messages, message_page=message_page, message_search=message_search, message_status_filter=message_status_filter, message_status_counts=message_status_counts, ambiguous_message_count=ambiguous_message_count, queue_health=queue_health, messages_available=messages_available, service_messages_available=service_messages_available, products=products, search=search, eligible_total=eligible_total, service_eligible_total=service_eligible_total, mail_configured=configured, mail_note=note, test_address=current_app.config.get("MAIL_TEST_ADDRESS", ""), send_key=uuid4().hex, service_send_key=uuid4().hex, promotional_templates=promotional_templates, default_promotional_template_id=default_promotional_template_id, service_templates=service_templates, suppression_schema_ready=suppression_schema_ready, suppression_cases=suppression_cases, suppression_events=suppression_events, investigation_schema_ready=investigation_schema_ready, investigations=investigations, investigation_events_by_id=investigation_events_by_id, attempts_by_message=attempts_by_message, worker_health=worker_health)


@admin_bp.post("/email/send-manual")
@login_required
def send_manual_customer_email():
    flash(
        "Legacy manual promotional sends are paused. Use the marketing campaign centre "
        "to draft, preview, and schedule an approved campaign; no message was queued.",
        "warning",
    )
    return redirect(url_for("admin.email_campaigns"))

    from sqlalchemy import inspect
    from app.admin.email_studio import _product_card
    from app.services.customer_mail import mail_configuration_status, queue_email
    from app.services.email_studio import EmailContentError, render_studio_message, validate_email_blocks, validate_variables
    from app.services.settings import current_settings
    from app.services.whatsapp import build_general_message, whatsapp_text_link

    inspector = inspect(db.engine)
    if not all(model_schema_ready(model, inspector) for model in (CustomerAccount, EmailMessage, CustomerToken)):
        flash("Email was not sent. Customer accounts, message history, and unsubscribe-token tables must be available first.", "error")
        return redirect(url_for("admin.email_center"))
    try:
        batch_key = str(UUID(request.form.get("send_key", "")))
    except (ValueError, TypeError, AttributeError):
        flash("Email was not sent because its one-time send key was invalid. Refresh the email centre and try again.", "error")
        return redirect(url_for("admin.email_center"))

    selected_ids = set()
    for raw_id in request.form.getlist("account_ids"):
        try:
            selected_ids.add(int(raw_id))
        except (TypeError, ValueError):
            continue
    if len(selected_ids) > 500:
        flash("This manual send is limited to 500 recipients per request. Nothing was sent.", "error")
        return redirect(url_for("admin.email_center"))
    from app.services.marketing_eligibility import evaluate_marketing_eligibility
    eligible_query = CustomerAccount.query.filter_by(active=True, marketing_status="subscribed")
    if request.form.get("all_eligible") == "yes":
        if eligible_query.count() > 500:
            flash("This manual send is limited to 500 recipients. Use the Email Studio recipient picker to send a smaller confirmed batch.", "error")
            return redirect(url_for("admin.email_center"))
        candidates = eligible_query.order_by(CustomerAccount.id).limit(501).all()
        accounts = [account for account in candidates if evaluate_marketing_eligibility(account).eligible][:500]
    else:
        candidates = eligible_query.filter(CustomerAccount.id.in_(selected_ids)).order_by(CustomerAccount.id).all() if selected_ids else []
        accounts = [account for account in candidates if evaluate_marketing_eligibility(account).eligible]
    if not accounts:
        flash("Choose active customers who explicitly subscribed to marketing before sending.", "error")
        return redirect(url_for("admin.email_center"))
    if len(accounts) > 1 and request.form.get("confirm_send", "").strip() != f"SEND {len(accounts)}":
        flash(f"Email not sent. Type SEND {len(accounts)} to confirm the exact recipient count.", "warning")
        return redirect(url_for("admin.email_center"))

    selected_template = None
    template_id_raw = request.form.get("template_id", "").strip()
    if model_schema_ready(EmailTemplate, inspector):
        if template_id_raw:
            try:
                selected_template = EmailTemplate.query.filter_by(id=int(template_id_raw), category="promotion").first()
            except (TypeError, ValueError):
                selected_template = None
            if not selected_template:
                flash("The selected promotional template is unavailable. Refresh the page and choose a saved template.", "error")
                return redirect(url_for("admin.email_center"))
        else:
            selected_template = EmailTemplate.query.filter_by(category="promotion").order_by(EmailTemplate.updated_at.desc(), EmailTemplate.id.desc()).first()

    subject = (request.form.get("subject", "").strip() or (selected_template.subject if selected_template else "Fresh picks from FityStores"))[:200]
    headline = (request.form.get("headline", "").strip() or (selected_template.headline if selected_template else "Selected for you"))[:200]
    body = (request.form.get("body", "").strip() or (selected_template.message if selected_template else "Discover current picks from the BEI FITS catalogue."))[:5000]
    try:
        blocks = validate_email_blocks(selected_template.blocks_json, "promotion") if selected_template else []
    except EmailContentError as exc:
        flash("The saved promotional template could not be loaded: " + str(exc), "error")
        return redirect(url_for("admin.email_center"))
    if not blocks:
        blocks = [
            {"type": "heading", "text": headline, "align": "left"},
            {"type": "paragraph", "text": body, "align": "left"},
            {"type": "product_grid"},
        ]
    else:
        heading_updated = paragraph_updated = False
        for block in blocks:
            if block["type"] == "heading" and not heading_updated:
                block["text"], heading_updated = headline, True
            elif block["type"] == "paragraph" and not paragraph_updated:
                block["text"], paragraph_updated = body, True
        if not heading_updated:
            blocks.insert(0, {"type": "heading", "text": headline, "align": "left"})
        if not paragraph_updated:
            insert_at = 1 if blocks and blocks[0]["type"] == "heading" else 0
            blocks.insert(insert_at, {"type": "paragraph", "text": body, "align": "left"})

    try:
        validate_variables(subject, "promotion")
        validate_variables(headline, "promotion")
        validate_variables(body, "promotion")
        blocks = validate_email_blocks(blocks, "promotion")
    except EmailContentError as exc:
        flash("Email was not sent: " + str(exc), "error")
        return redirect(url_for("admin.email_center"))

    configured, note = mail_configuration_status()
    if not configured:
        flash("Email was not sent: " + note, "error")
        return redirect(url_for("admin.email_center"))
    base_url = (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")
    parsed_base = urlparse(base_url)
    if parsed_base.scheme != "https" or not parsed_base.netloc:
        flash("Email was not sent. Set PUBLIC_BASE_URL to the canonical HTTPS store origin first.", "error")
        return redirect(url_for("admin.email_center"))

    product_ids = []
    for raw_id in request.form.getlist("product_ids"):
        try:
            product_ids.append(int(raw_id))
        except (TypeError, ValueError):
            continue
    for block in blocks:
        if block["type"] == "image_banner" or block["type"] == "button" and block.get("target") == "product":
            if block.get("product_id"):
                product_ids.append(int(block["product_id"]))
    product_ids = list(dict.fromkeys(product_ids))
    if len(product_ids) > 30:
        flash("Choose no more than 30 products for one promotional email.", "error")
        return redirect(url_for("admin.email_center"))
    if any(block["type"] == "product_grid" for block in blocks) and not product_ids:
        featured = Product.query.filter_by(active=True, featured=True).order_by(Product.name).limit(30).all()
        product_ids = [product.id for product in featured if product.display_stock_quantity > 0][:3]
        if not product_ids:
            available = Product.query.filter_by(active=True).order_by(Product.name).limit(100).all()
            product_ids = [product.id for product in available if product.display_stock_quantity > 0][:3]
    if product_ids:
        found = Product.query.filter(Product.id.in_(product_ids), Product.active.is_(True)).all()
        product_map = {product.id: product for product in found}
        if any(product_id not in product_map or product_map[product_id].display_stock_quantity <= 0 for product_id in product_ids):
            flash("A product in this email is no longer active or in stock. Refresh the product list and try again.", "error")
            return redirect(url_for("admin.email_center"))
        products = [_product_card(product_map[product_id]) for product_id in product_ids]
    else:
        products = []
        blocks = [block for block in blocks if block["type"] != "product_grid"]
    if products and not any(block["type"] == "product_grid" for block in blocks):
        blocks.append({"type": "product_grid"})

    design = {}
    for block in blocks:
        if block["type"] == "design":
            design = {key: block[key] for key in ("hero_background", "text_color", "accent_color", "section_background", "footer_note", "preheader") if key in block}
            break

    batch_sent = batch_failed = 0
    for account in accounts:
        key = f"admin-manual:{batch_key}:{account.id}"
        prior = EmailMessage.query.filter_by(idempotency_key=key).first()
        if prior and prior.status in {"queued", "sent", "delivered"}:
            batch_sent += 1
            continue
        token = token_urlsafe(32)
        try:
            db.session.add(CustomerToken(account_id=account.id, purpose="unsubscribe", token_hash=hashlib.sha256(token.encode()).hexdigest(), expires_at=datetime.utcnow() + timedelta(days=3650)))
            db.session.commit()
        except Exception:
            db.session.rollback()
            batch_failed += 1
            continue
        unsubscribe_url = base_url + url_for("customer.unsubscribe", token=token)
        first_name = (account.display_name or account.email.partition("@")[0]).strip().split()[0]
        settings = current_settings()
        shop_url = base_url + url_for("public.shop")
        try:
            rendered_subject, html_body, text_body = render_studio_message(
                "promotion", subject, headline, body,
                {"customer_name": first_name, "unsubscribe_link": unsubscribe_url},
                blocks=blocks, products=products, primary_url=shop_url,
                primary_label="Explore Collection", shop_url=shop_url,
                logo_url=base_url + url_for("static", filename="images/mainLogo-160.png"),
                unsubscribe_url=unsubscribe_url, site_url=base_url,
                contact_url=base_url + url_for("public.contact"),
                hero_image_url=base_url + url_for("static", filename="images/shop-hero/email-removebg-preview.png"),
                about_url=base_url + url_for("public.about"),
                preferences_url=base_url + url_for("customer.dashboard"),
                whatsapp_url=whatsapp_text_link(settings, build_general_message(settings)),
                social_icon_urls={name: base_url + url_for("static", filename=f"images/email-icons/fa-{name}.png") for name in ("facebook", "instagram", "tiktok", "whatsapp")},
                design=design,
            )
        except EmailContentError as exc:
            current_app.logger.warning("manual_promotion_render_failed template_id=%s reason=%s", selected_template.id if selected_template else None, exc)
            db.session.rollback()
            batch_failed += 1
            continue
        try:
            message = queue_email(account.email, rendered_subject, "marketing_campaign", key,
                                  account_id=account.id, template_id=selected_template.id if selected_template else None,
                                  html_body=html_body, text_body=text_body)
            if message.status in {"queued", "sent", "delivered"}:
                batch_sent += 1
            else:
                batch_failed += 1
        except Exception:
            db.session.rollback()
            batch_failed += 1
    flash(f"Manual email result: queued {batch_sent}; failed or suppressed {batch_failed}. Queued messages are not yet provider-accepted or delivered.", "success" if batch_sent and not batch_failed else "warning")
    return redirect(url_for("admin.email_center"))


@admin_bp.post("/email/send-service")
@login_required
def send_service_customer_email():
    """Queue a manually confirmed administrator-authored marketing message."""
    flash(
        "Legacy administrator-authored marketing sends are paused. Use the marketing "
        "campaign centre; no message was queued.",
        "warning",
    )
    return redirect(url_for("admin.email_campaigns"))

    from sqlalchemy import inspect
    from app.services.customer_mail import mail_configuration_status, queue_branded_email

    inspector = inspect(db.engine)
    if not all(model_schema_ready(model, inspector) for model in (CustomerAccount, EmailMessage, FinancialAuditEvent)):
        flash("Service message not sent. Customer accounts, email history, or audit storage is unavailable.", "error")
        return redirect(url_for("admin.email_center"))
    try:
        batch_key = str(UUID(request.form.get("service_send_key", "")))
    except (ValueError, TypeError, AttributeError):
        flash("Service message not sent because its one-time send key was invalid. Refresh and try again.", "error")
        return redirect(url_for("admin.email_center"))

    selected_ids = set()
    for raw_id in request.form.getlist("account_ids"):
        try:
            selected_ids.add(int(raw_id))
        except (TypeError, ValueError):
            continue
    if len(selected_ids) > 500:
        flash("Service updates are limited to 500 recipients per send. Nothing was sent.", "error")
        return redirect(url_for("admin.email_center"))

    eligible_query = CustomerAccount.query.filter_by(active=True, marketing_status="subscribed").filter(
        CustomerAccount.email_verified_at.isnot(None),
        CustomerAccount.marketing_withdrawn_at.is_(None),
    )
    if request.form.get("service_all_eligible") == "yes":
        if eligible_query.count() > 500:
            flash("There are more than 500 eligible subscribers. Search for a smaller group and select recipients individually.", "error")
            return redirect(url_for("admin.email_center"))
        accounts = eligible_query.order_by(CustomerAccount.id).limit(500).all()
    else:
        accounts = eligible_query.filter(CustomerAccount.id.in_(selected_ids)).order_by(CustomerAccount.id).all() if selected_ids else []
    if not accounts:
        flash("Select at least one active, verified subscribed customer who remains eligible for promotional email.", "error")
        return redirect(url_for("admin.email_center"))
    if len(accounts) > 1 and request.form.get("service_confirm_send", "").strip() != f"SEND {len(accounts)}":
        flash(f"Message not queued. Type SEND {len(accounts)} to confirm the exact recipient count.", "warning")
        return redirect(url_for("admin.email_center"))

    subject = request.form.get("service_subject", "").strip()[:200]
    body = request.form.get("service_body", "").strip()[:5000]
    if not subject or not body:
        flash("Message not queued. Enter both a subject and message.", "error")
        return redirect(url_for("admin.email_center"))
    configured, note = mail_configuration_status()
    if not configured:
        flash("Message not queued: " + note, "error")
        return redirect(url_for("admin.email_center"))

    sent = failed = 0
    for account in accounts:
        key = f"admin-service-batch:{batch_key}:{account.id}"
        prior = EmailMessage.query.filter_by(idempotency_key=key).first()
        if prior and prior.status in {"sent", "delivered"}:
            sent += 1
            continue
        try:
            message = queue_branded_email(
                account.email, subject, "marketing_campaign", key,
                "A service update from FityStores", [body], account_id=account.id,
            )
            db.session.add(FinancialAuditEvent(
                admin=current_user, event_type="customer_service_email",
                entity_type="CustomerAccount", entity_id=account.id,
                note=f"EmailMessage {message.id}: {message.status}",
            ))
            db.session.commit()
            if message.status in {"queued", "sent", "delivered"}:
                sent += 1
            else:
                failed += 1
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Manual service email failed for customer account %s", account.id)
            failed += 1
    flash(f"Administrator-authored message result: queued {sent}; failed {failed}. Queued messages have not yet been accepted by the provider or delivered.", "success" if sent and not failed else "warning")
    return redirect(url_for("admin.email_center"))


@admin_bp.route("/email/automation", methods=["GET", "POST"])
@login_required
def email_automation():
    from sqlalchemy import inspect

    inspector = inspect(db.engine)
    needed = (
        MarketingAutomationSettings, EmailCampaign, EmailCampaignRecipient,
        EmailMessage, CustomerToken, CustomerAccount, Product,
    )
    missing = [
        item for model in needed
        for item in model_schema_missing(model, inspector)
    ]
    if missing:
        return render_template(
            "admin/email_automation.html", title="Email automation",
            schema_ready=False, missing=missing,
        )

    settings = db.session.get(MarketingAutomationSettings, 1)
    if settings is None:
        settings = MarketingAutomationSettings(
            id=1, enabled=False, daily_goodies_enabled=False,
            daily_goodies_hour=9, weekly_picks_enabled=False,
            weekly_picks_weekday=0, weekly_picks_hour=10,
            product_digest_enabled=True, re_engagement_enabled=True,
            re_engagement_days=90,
            abandoned_cart_enabled=False, abandoned_cart_minutes=180,
            timezone_name="Africa/Nairobi",
        )

    if request.method == "POST":
        def schedule_number(field, minimum, maximum):
            try:
                value = int(request.form.get(field, ""))
            except (TypeError, ValueError):
                raise ValueError(f"Enter a valid value for {field.replace('_', ' ')}.") from None
            if not minimum <= value <= maximum:
                raise ValueError(
                    f"{field.replace('_', ' ').capitalize()} must be between {minimum} and {maximum}."
                )
            return value

        try:
            settings.enabled = request.form.get("enabled") == "1"
            settings.daily_goodies_enabled = request.form.get("daily_goodies_enabled") == "1"
            settings.daily_goodies_hour = schedule_number("daily_goodies_hour", 0, 23)
            settings.weekly_picks_enabled = request.form.get("weekly_picks_enabled") == "1"
            settings.weekly_picks_weekday = schedule_number("weekly_picks_weekday", 0, 6)
            settings.weekly_picks_hour = schedule_number("weekly_picks_hour", 0, 23)
            settings.product_digest_enabled = request.form.get("product_digest_enabled") == "1"
            settings.re_engagement_enabled = request.form.get("re_engagement_enabled") == "1"
            settings.re_engagement_days = schedule_number("re_engagement_days", 30, 365)
            settings.abandoned_cart_enabled = request.form.get("abandoned_cart_enabled") == "1"
            settings.abandoned_cart_minutes = schedule_number("abandoned_cart_minutes", 5, 10080)
            db.session.add(settings)
            from app.services.marketing_campaign_auto_schedule import cancel_automated_campaigns
            paused_types = []
            if not settings.enabled or not settings.daily_goodies_enabled:
                paused_types.append("daily_goodies")
            if not settings.enabled or not settings.weekly_picks_enabled:
                paused_types.append("weekly_picks")
            if not settings.enabled or not settings.product_digest_enabled:
                paused_types.append("product_digest")
            if not settings.enabled or not settings.re_engagement_enabled:
                paused_types.append("re_engagement")
            cancellation = cancel_automated_campaigns(paused_types)
            db.session.commit()
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "error")
            return redirect(url_for("admin.email_automation"))
        except SQLAlchemyError:
            db.session.rollback()
            current_app.logger.exception("Marketing automation settings could not be saved.")
            flash("Automation settings could not be saved. No settings were changed.", "error")
            return redirect(url_for("admin.email_automation"))

        message = "Automation settings saved."
        if cancellation["cancelled"]:
            message += f" Cancelled {cancellation['cancelled']} pending automated campaign(s)."
        if cancellation["in_progress"]:
            message += " A campaign already being dispatched could not be cancelled."
        flash(message, "success" if not cancellation["in_progress"] else "warning")
        return redirect(url_for("admin.email_automation"))

    from app.services.marketing_automation import next_scheduled_runs
    upcoming = [
        (label, scheduled.strftime("%a, %d %b %Y at %H:%M"))
        for label, scheduled in next_scheduled_runs(settings)
    ]
    generated_campaigns = EmailCampaign.query.filter(or_(
        EmailCampaign.generation_key.like("prepare:daily_goodies:%"),
        EmailCampaign.generation_key.like("prepare:weekly_picks:%"),
        EmailCampaign.generation_key.like("prepare:abandoned_cart:%"),
        EmailCampaign.generation_key.like("prepare:product_digest:%"),
        EmailCampaign.generation_key.like("prepare:re_engagement:%"),
    )).order_by(EmailCampaign.created_at.desc(), EmailCampaign.id.desc()).limit(10).all()
    return render_template(
        "admin/email_automation.html", title="Email automation",
        schema_ready=True, automation_settings=settings, upcoming=upcoming,
        generated_campaigns=generated_campaigns,
    )


@admin_bp.get("/email/automation/preview/<campaign_type>")
@login_required
def email_automation_preview(campaign_type):
    return Response("Email automation is disabled. Use the manual customer email centre.", status=410)


@admin_bp.route("/email/campaigns", methods=["GET", "POST"])
@login_required
def email_campaigns():
    from sqlalchemy import inspect
    from app.services.marketing_campaigns import (
        campaign_product_ids, validate_campaign_content,
    )

    inspector = inspect(db.engine)
    needed = (EmailCampaign, EmailCampaignRecipient, CustomerAccount, Product, EmailMessage, CustomerToken)
    schema_ready = all(model_schema_ready(model, inspector) for model in needed)
    if not schema_ready:
        flash("Campaign management is unavailable until the explicit marketing campaign schema is applied.", "warning")
        return redirect(url_for("admin.email_center"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        subject = request.form.get("subject", "").strip()
        body = request.form.get("body", "").strip()
        campaign_type = request.form.get("campaign_type", "").strip()
        try:
            product_ids = campaign_product_ids(json.dumps(request.form.getlist("product_ids")))
            validate_campaign_content(
                name=name, subject=subject, body=body,
                campaign_type=campaign_type, product_ids=product_ids,
                require_products=False,
            )
            campaign = EmailCampaign(
                name=name, subject=subject, body=body,
                campaign_type=campaign_type,
                product_ids_json=json.dumps(product_ids),
                status="draft", created_by_id=current_user.id,
            )
            db.session.add(campaign)
            db.session.commit()
        except (ValueError, SQLAlchemyError) as exc:
            db.session.rollback()
            flash(str(exc) if isinstance(exc, ValueError) else "Campaign draft could not be saved.", "error")
            return redirect(url_for("admin.email_campaigns"))
        flash("Campaign draft saved. Preview it before scheduling; it has not been sent.", "success")
        return redirect(url_for("admin.email_campaign_detail", campaign_id=campaign.id))

    from app.services.email_purpose import MARKETING_CAMPAIGN_TYPES
    from app.services.marketing_campaigns import campaign_type_enabled
    campaigns = EmailCampaign.query.order_by(EmailCampaign.created_at.desc()).limit(100).all()
    products = Product.query.filter_by(active=True).order_by(Product.name).limit(200).all()
    return render_template(
        "admin/email_campaigns.html", title="Marketing campaigns",
        campaign=None, campaigns=campaigns, recipients=[], products=products,
        selected_product_ids=[],
        campaign_types=sorted(MARKETING_CAMPAIGN_TYPES),
        type_enabled=campaign_type_enabled, preview_html=None, preview_text=None,
        preparation_enabled=bool(current_app.config.get("EMAIL_MARKETING_PREPARATION_ENABLED", False)),
        eligible_count=None, exclusion_summary={}, queue_enabled=bool(
            current_app.config.get("EMAIL_MARKETING_QUEUE_ENABLED", False)
        ),
    )


@admin_bp.route("/email/campaigns/<int:campaign_id>", methods=["GET", "POST"])
@login_required
def email_campaign_detail(campaign_id):
    from sqlalchemy import inspect
    from app.services.marketing_campaigns import (
        campaign_product_ids, campaign_recovery_candidate_count, campaign_type_enabled, parse_schedule,
        dispatch_campaign_now, prepare_campaign_now,
        recover_confirmed_campaign_rejections, render_campaign, schedule_campaign,
        set_campaign_status,
        validate_campaign_content,
    )
    from app.services.email_purpose import MARKETING_CAMPAIGN_TYPES

    inspector = inspect(db.engine)
    needed = (EmailCampaign, EmailCampaignRecipient, CustomerAccount, Product, EmailMessage, CustomerToken)
    if not all(model_schema_ready(model, inspector) for model in needed):
        flash("Campaign management is unavailable until the explicit marketing campaign schema is applied.", "warning")
        return redirect(url_for("admin.email_center"))
    recovery_schema_ready = all(model_schema_ready(model, inspector) for model in (
        EmailDeliveryAttempt, EmailDeliveryInvestigation, EmailDeliveryInvestigationEvent,
    ))
    campaign = EmailCampaign.query.get_or_404(campaign_id)
    preview_html = preview_text = None
    eligible_count = None
    exclusion_summary = {}
    recovery_candidate_count = 0
    if request.method == "POST":
        action = request.form.get("action", "")
        try:
            if action in {"save", "preview", "schedule", "send_now"}:
                if campaign.status != "draft":
                    raise ValueError("Only a draft campaign's content can be changed.")
                name = request.form.get("name", "").strip()
                subject = request.form.get("subject", "").strip()
                body = request.form.get("body", "").strip()
                campaign_type = request.form.get("campaign_type", "").strip()
                product_ids = campaign_product_ids(json.dumps(request.form.getlist("product_ids")))
                validate_campaign_content(
                    name=name, subject=subject, body=body,
                    campaign_type=campaign_type, product_ids=product_ids,
                )
                changed = (
                    campaign.name != name or campaign.subject != subject
                    or campaign.body != body or campaign.campaign_type != campaign_type
                    or json.loads(campaign.product_ids_json or "[]") != product_ids
                )
                campaign.name, campaign.subject, campaign.body = name, subject, body
                campaign.campaign_type = campaign_type
                campaign.product_ids_json = json.dumps(product_ids)
                if changed:
                    campaign.previewed_at = None
                if action == "preview":
                    campaign.previewed_at = datetime.now(timezone.utc).replace(tzinfo=None)
                elif action == "schedule":
                    scheduled_for = parse_schedule(request.form.get("scheduled_for", ""))
                    report = schedule_campaign(
                        campaign, scheduled_for,
                        confirmed_count=request.form.get("confirmation", ""),
                    )
                    db.session.commit()
                    flash(
                        f"Campaign scheduled for {scheduled_for:%Y-%m-%d %H:%M UTC}. "
                        f"{report['eligible']} eligible; {report['excluded']} excluded. No email was sent.",
                        "success",
                    )
                    return redirect(url_for("admin.email_campaign_detail", campaign_id=campaign.id))
                elif action == "send_now":
                    report = prepare_campaign_now(
                        campaign, confirmed_count=request.form.get("send_confirmation", ""),
                    )
                    db.session.commit()
                    result = dispatch_campaign_now(campaign.id)
                    db.session.add(FinancialAuditEvent(
                        admin_id=current_user.id,
                        event_type="marketing_campaign_send_now",
                        entity_type="EmailCampaign",
                        entity_id=campaign.id,
                        note=(
                            f"provider_accepted={result['accepted']}; failed={result['failed']}; "
                            f"suppressed={result['suppressed']}; recovery_pending={result['recovery_queued']}"
                        ),
                    ))
                    db.session.commit()
                    flash(
                        f"Immediate campaign result: provider accepted {result['accepted']}; "
                        f"recovery pending {result['recovery_queued']}; failed {result['failed']}; "
                        f"suppressed {result['suppressed']}. Provider acceptance is not inbox delivery.",
                        "success" if (
                            result["accepted"] and not result["failed"]
                            and not result["suppressed"] and not result["recovery_queued"]
                        ) else "warning",
                    )
                    return redirect(url_for("admin.email_campaign_detail", campaign_id=campaign.id))
                db.session.commit()
                flash(
                    "Campaign preview recorded. Scheduling remains separately gated; no email was sent."
                    if action == "preview" else "Campaign draft saved.",
                    "success",
                )
            elif action in {"pause", "resume", "reschedule", "cancel", "discard"}:
                if action == "discard":
                    if campaign.status != "draft":
                        raise ValueError("Only an unscheduled draft can be discarded.")
                    campaign.status = "cancelled"
                    campaign.scheduled_for = None
                    campaign.approved_at = None
                else:
                    rescheduled_for = parse_schedule(request.form.get("scheduled_for", "")) if action == "reschedule" else None
                    set_campaign_status(campaign, action, scheduled_for=rescheduled_for)
                db.session.commit()
                action_label = "discarded" if action == "discard" else {
                    "pause": "paused", "resume": "resumed", "reschedule": "rescheduled",
                    "cancel": "cancelled",
                }[action]
                flash(f"Campaign draft {action_label}. No provider request was made.", "success")
            elif action == "recover_confirmed_401":
                if not recovery_schema_ready:
                    raise ValueError("Campaign recovery is unavailable until the email delivery audit schema is applied.")
                scheduled_for = parse_schedule(request.form.get("scheduled_for", ""))
                report = recover_confirmed_campaign_rejections(
                    campaign.id, current_user.id, scheduled_for=scheduled_for,
                    authorization=request.form.get("confirmation", ""),
                )
                db.session.commit()
                flash(
                    f"Recovery scheduled for {scheduled_for:%Y-%m-%d %H:%M UTC}: "
                    f"{report['requeued']} existing message(s) requeued, "
                    f"{report['suppressed']} no-longer-eligible recipient(s) suppressed. No email was sent by this action.",
                    "success",
                )
                return redirect(url_for("admin.email_campaign_detail", campaign_id=campaign.id))
            else:
                raise ValueError("Unsupported campaign action.")
        except (ValueError, SQLAlchemyError) as exc:
            db.session.rollback()
            flash(str(exc) if isinstance(exc, ValueError) else "Campaign change could not be saved.", "error")
        campaign = EmailCampaign.query.get_or_404(campaign_id)

    recipients = EmailCampaignRecipient.query.filter_by(
        campaign_id=campaign.id,
    ).order_by(EmailCampaignRecipient.id).limit(501).all()
    if recovery_schema_ready and campaign.status == "partial" and campaign.campaign_type == "custom":
        recovery_candidate_count = campaign_recovery_candidate_count(campaign)
    if campaign.status == "draft":
        from app.services.marketing_campaigns import audience_snapshot
        try:
            _accounts, eligible, exclusion_summary = audience_snapshot(
                campaign, datetime.now(timezone.utc).replace(tzinfo=None),
            )
            eligible_count = len(eligible)
        except ValueError as exc:
            exclusion_summary = {str(exc): 0}
    if campaign.previewed_at:
        try:
            preview_html, preview_text, _products = render_campaign(
                campaign, None, url_for("customer.unsubscribe", token="PREVIEW_ONLY", _external=True),
            )
        except (ValueError, KeyError):
            preview_html = preview_text = None
    products = Product.query.filter_by(active=True).order_by(Product.name).limit(200).all()
    return render_template(
        "admin/email_campaigns.html", title=campaign.name,
        campaign=campaign, campaigns=[], recipients=recipients,
        selected_product_ids=json.loads(campaign.product_ids_json or "[]"),
        products=products, campaign_types=sorted(MARKETING_CAMPAIGN_TYPES),
        type_enabled=campaign_type_enabled, preview_html=preview_html,
        preview_text=preview_text, eligible_count=eligible_count,
        exclusion_summary=exclusion_summary,
        recovery_candidate_count=recovery_candidate_count,
        queue_enabled=bool(current_app.config.get("EMAIL_MARKETING_QUEUE_ENABLED", False)),
          preparation_enabled=bool(current_app.config.get("EMAIL_MARKETING_PREPARATION_ENABLED", False)),
    )


@admin_bp.post("/email/customers/<int:account_id>/message")
@login_required
def email_customer_message(account_id):
    flash(
        "Individual administrator-authored messages are not processed by the isolated "
        "marketing campaign worker. Use an approved campaign instead; no message was queued.",
        "warning",
    )
    return redirect(url_for("admin.email_campaigns"))

    from app.services.customer_mail import queue_branded_email
    from sqlalchemy import inspect
    inspector = inspect(db.engine)
    if not all(model_schema_ready(model, inspector) for model in (CustomerAccount, EmailMessage, FinancialAuditEvent)):
        flash("Message not sent. Required customer account, email history, or audit schema is unavailable; no email was attempted.", "error")
        return redirect(url_for("admin.email_center"))
    account = CustomerAccount.query.get_or_404(account_id)
    subject = request.form.get("subject", "").strip()[:200]
    body = request.form.get("body", "").strip()[:5000]
    if request.form.get("confirm_send") != "yes" or not account.active or not account.email_verified_at or not subject or not body:
        flash("Choose an active verified customer, enter a subject and message, and confirm the send.", "error")
    else:
        try:
            send_key = str(UUID(request.form.get("send_key", "")))
        except (ValueError, TypeError, AttributeError):
            flash("Message not sent because its one-time send key was invalid. Refresh and try again.", "error")
            return redirect(url_for("admin.email_center"))
        result = queue_branded_email(account.email, subject, "marketing_campaign", f"admin-message:{account.id}:{send_key}", "A message from FityStores", [body], account_id=account.id)
        db.session.add(FinancialAuditEvent(admin=current_user, event_type="customer_service_email", entity_type="CustomerAccount", entity_id=account.id, note=f"EmailMessage {result.id}: {result.status}"))
        db.session.commit()
        flash("Service message status: " + result.status, "success" if result.status in {"sent", "queued"} else "error")
    return redirect(url_for("admin.email_center"))


@admin_bp.post("/email/customers/<int:account_id>/suppress")
@login_required
def suppress_customer_marketing(account_id):
    from sqlalchemy import inspect
    from app.services.marketing_suppressions import record_suppression
    inspector = inspect(db.engine)
    if not model_schema_ready(MarketingSuppressionCase, inspector) or not model_schema_ready(MarketingSuppressionEvent, inspector):
        flash("Suppression controls are unavailable until the suppression schema migration is applied.", "warning")
        return redirect(url_for("admin.email_center"))
    reason = request.form.get("reason", "").strip()[:2000]
    if len(reason) < 8:
        flash("Enter a clear reason of at least 8 characters before suppressing this address.", "error")
        return redirect(url_for("admin.email_center"))
    account = CustomerAccount.query.get_or_404(account_id)
    record_suppression(
        account.id, source="admin", reason_code="admin_review", reason_text=reason,
        actor_type="admin", admin_id=current_user.id,
    )
    db.session.add(CustomerConsentEvent(account_id=account.id, event="suppressed", method="admin_suppression", wording_version="2026-10"))
    db.session.add(FinancialAuditEvent(admin=current_user, event_type="customer_marketing_suppressed", entity_type="CustomerAccount", entity_id=account.id, note="Admin suppression: " + reason))
    db.session.commit()
    flash("Address suppressed from marketing campaigns.", "success")
    return redirect(url_for("admin.email_center"))


@admin_bp.post("/email/messages/<int:message_id>/quarantine-legacy")
@login_required
def quarantine_legacy_email_payload(message_id):
    from sqlalchemy import inspect
    from app.services.email_legacy_reviews import quarantine_incomplete_legacy_message
    if not inspect(db.engine).has_table("email_legacy_payload_review_event"):
        flash("Legacy payload review is unavailable until the customer email migration is complete.", "warning")
        return redirect(url_for("admin.email_center"))
    try:
        quarantine_incomplete_legacy_message(
            message_id, actor_admin_id=current_user.id,
            reason=request.form.get("reason", ""),
            provider_outcome=request.form.get("provider_outcome", "unknown"),
            provider_evidence=request.form.get("provider_evidence", ""),
        )
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "warning")
    except Exception as exc:
        db.session.rollback()
        current_app.logger.error("legacy_email_quarantine_failed message_id=%s error_type=%s", message_id, type(exc).__name__)
        flash("The legacy message could not be quarantined for review.", "error")
    else:
        flash("Message quarantined. Its original content and delivery history are retained; no email was sent.", "success")
    return redirect(url_for("admin.email_center"))


@admin_bp.post("/email/messages/<int:message_id>/investigate")
@login_required
def open_email_delivery_investigation(message_id):
    from app.services.email_delivery_investigations import InvestigationError, open_investigation
    try:
        open_investigation(message_id, current_user.id, request.form.get("reason", ""))
    except InvestigationError as exc:
        db.session.rollback()
        flash(str(exc), "warning")
    except Exception as exc:
        db.session.rollback()
        current_app.logger.error("email_investigation_open_failed message_id=%s error_type=%s", message_id, type(exc).__name__)
        flash("Investigation could not be opened. Check that the email operations migration is ready.", "error")
    else:
        flash("Delivery investigation opened. The original message will not be resent automatically.", "success")
    return redirect(url_for("admin.email_center", message_q=request.form.get("return_q", "")))


@admin_bp.post("/email/investigations/<int:investigation_id>/update")
@login_required
def update_email_delivery_investigation(investigation_id):
    from app.services.email_delivery_investigations import InvestigationError, update_investigation
    try:
        update_investigation(
            investigation_id, current_user.id,
            status=request.form.get("status", ""),
            evidence_summary=request.form.get("evidence_summary", ""),
            evidence_source=request.form.get("evidence_source", ""),
            explanation=request.form.get("explanation", ""),
        )
    except InvestigationError as exc:
        db.session.rollback()
        flash(str(exc), "warning")
    except Exception as exc:
        db.session.rollback()
        current_app.logger.error("email_investigation_update_failed investigation_id=%s error_type=%s", investigation_id, type(exc).__name__)
        flash("Investigation update could not be saved.", "error")
    else:
        flash("Investigation evidence and status were recorded in the audit history.", "success")
    return redirect(url_for("admin.email_center"))


@admin_bp.post("/email/investigations/<int:investigation_id>/recover")
@login_required
def recover_email_delivery_investigation(investigation_id):
    from app.services.email_delivery_investigations import InvestigationError, recover_confirmed_non_acceptance
    try:
        recovered = recover_confirmed_non_acceptance(
            investigation_id, current_user.id,
            authorization=request.form.get("confirmation", ""),
            replacement_subject=request.form.get("replacement_subject", ""),
            replacement_text=request.form.get("replacement_text", ""),
        )
    except InvestigationError as exc:
        db.session.rollback()
        flash(str(exc), "warning")
    except Exception as exc:
        db.session.rollback()
        current_app.logger.error("email_investigation_recovery_failed investigation_id=%s error_type=%s", investigation_id, type(exc).__name__)
        flash("Recovery could not be authorized or saved.", "error")
    else:
        flash(f"A new linked outbox message ({recovered.id}) was queued. It will recheck current eligibility before provider dispatch.", "success")
    return redirect(url_for("admin.email_center"))


@admin_bp.post("/email/suppression-cases/<int:case_id>/clear")
@login_required
def clear_customer_marketing_suppression(case_id):
    from sqlalchemy import inspect
    inspector = inspect(db.engine)
    if not model_schema_ready(MarketingSuppressionCase, inspector) or not model_schema_ready(MarketingSuppressionEvent, inspector):
        flash("Suppression review is unavailable until the suppression schema migration is applied.", "warning")
        return redirect(url_for("admin.email_center"))
    reason = request.form.get("reason", "").strip()[:2000]
    if len(reason) < 8:
        flash("Enter a clear review reason of at least 8 characters before clearing this case.", "error")
        return redirect(url_for("admin.email_center"))
    case_reference = db.session.get(MarketingSuppressionCase, case_id)
    if case_reference is None:
        flash("That suppression case could not be found.", "warning")
        return redirect(url_for("admin.email_center"))
    from app.services.marketing_suppressions import lock_marketing_account
    account = lock_marketing_account(case_reference.account_id)
    if account is None:
        db.session.rollback()
        flash("The customer account could not be found; no change was made.", "error")
        return redirect(url_for("admin.email_center"))
    case = db.session.execute(
        select(MarketingSuppressionCase).where(
            MarketingSuppressionCase.id == case_id,
            MarketingSuppressionCase.account_id == account.id,
        ).with_for_update()
    ).scalar_one_or_none()
    if case is None or case.cleared_at is not None:
        db.session.rollback()
        flash("That suppression case is no longer active.", "warning")
        return redirect(url_for("admin.email_center"))
    now = datetime.utcnow()
    case.cleared_at = now
    case.cleared_by_admin_id = current_user.id
    case.clearance_reason = reason
    db.session.add(MarketingSuppressionEvent(
        suppression_case_id=case.id, account_id=case.account_id,
        event_type="suppression_cleared", actor_type="admin", admin_id=current_user.id,
        source=case.source, reason_code=case.reason_code, reason_text=reason,
        occurred_at=now, provider_name=case.provider_name,
        idempotency_key=f"clear:{case.id}:{uuid4().hex}",
    ))
    other_active = MarketingSuppressionCase.query.filter(
        MarketingSuppressionCase.account_id == account.id,
        MarketingSuppressionCase.id != case.id,
        MarketingSuppressionCase.cleared_at.is_(None),
    ).count()
    # Clearance is never consent. A new explicit customer opt-in is required.
    account.marketing_status = "suppressed" if other_active else "unsubscribed"
    db.session.add(FinancialAuditEvent(
        admin=current_user, event_type="customer_marketing_suppression_cleared",
        entity_type="MarketingSuppressionCase", entity_id=account.id,
        note=f"Reviewed suppression case {case.id}: {reason}",
    ))
    db.session.commit()
    flash("Suppression case cleared after review. The customer is not subscribed; fresh consent is still required.", "success")
    return redirect(url_for("admin.email_center"))

@admin_bp.post("/email/customers/<int:account_id>/active")
@login_required
def set_customer_active(account_id):
    from flask import abort
    from app.services.marketing_suppressions import lock_marketing_account
    account = lock_marketing_account(account_id)
    if account is None:
        abort(404)
    account.active = request.form.get("active") == "yes"
    db.session.add(FinancialAuditEvent(admin=current_user, event_type="customer_account_activation_changed", entity_type="CustomerAccount", entity_id=account.id, note="active" if account.active else "inactive"))
    db.session.commit()
    flash("Customer account updated.", "success")
    return redirect(url_for("admin.email_center"))


@admin_bp.post("/email/customers/<int:account_id>/remove")
@login_required
def remove_customer_account(account_id):
    from app.services.customer_account_cleanup import (
        CustomerCleanupBlocked,
        anonymize_customer_account,
    )

    if request.form.get("confirmation", "").strip() != f"DELETE CUSTOMER {account_id}":
        flash(f"Account removal stopped. Type DELETE CUSTOMER {account_id} exactly to confirm.", "error")
        return redirect(url_for("admin.email_center"))

    try:
        result = anonymize_customer_account(
            account_id,
            admin_id=current_user.id,
            delete_orders=request.form.get("delete_orders") == "yes",
            delete_payment_proofs=request.form.get("delete_payment_proofs") == "yes",
            delete_reviews=request.form.get("delete_reviews") == "yes",
            delete_referral_history=request.form.get("delete_referral_history") == "yes",
            delete_product_exposure=request.form.get("delete_product_exposure") == "yes",
            delete_email_drafts=request.form.get("delete_email_drafts") == "yes",
            delete_contact_activity=request.form.get("delete_contact_activity") == "yes",
        )
        if result is None:
            db.session.rollback()
            flash("Customer account was not found; no data was changed.", "warning")
            return redirect(url_for("admin.email_center"))
        db.session.commit()
    except CustomerCleanupBlocked as exc:
        db.session.rollback()
        flash(str(exc), "warning")
        return redirect(url_for("admin.email_center"))
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Customer account removal failed; transaction rolled back")
        flash("Account removal failed and was rolled back. Check the server log for details.", "error")
        return redirect(url_for("admin.email_center"))

    failed_proof_deletes = 0
    for path in result["proof_paths"]:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            failed_proof_deletes += 1
            current_app.logger.exception("Could not remove customer payment proof %s", path.name)

    counts = result["counts"]
    message = (
        "Account access and personal identifiers were removed. Pending email was suppressed; "
        "message content and recipient details were redacted while delivery audit metadata was retained. "
        "The anonymous account record, linked orders, and financial records remain to preserve "
        "historical records and valid database relationships."
    )
    if counts.get("orders_preserved"):
        message += f" Retained and anonymized {counts['orders_preserved']} linked historical order(s)."
    if counts.get("reviews"):
        message += f" Deleted {counts['reviews']} review(s)."
    if failed_proof_deletes:
        message += f" {failed_proof_deletes} payment proof file(s) could not be removed; check the server log."
        flash(message, "warning")
    else:
        flash(message, "success")
    return redirect(url_for("admin.email_center"))


@admin_bp.post("/email/customers/<int:account_id>/permanently-delete")
@login_required
def permanently_delete_customer_account(account_id):
    from app.services.customer_account_cleanup import (
        CustomerCleanupBlocked,
        permanently_delete_customer_account as purge_customer_account,
    )

    if request.form.get("confirmation", "").strip() != f"PURGE CUSTOMER {account_id}":
        flash(
            f"Permanent deletion stopped. Type PURGE CUSTOMER {account_id} exactly to confirm.",
            "error",
        )
        return redirect(url_for("admin.email_center"))

    try:
        result = purge_customer_account(account_id, admin_id=current_user.id)
        if result is None:
            db.session.rollback()
            flash("Customer account was not found; no data was changed.", "warning")
            return redirect(url_for("admin.email_center"))
        db.session.commit()
    except CustomerCleanupBlocked as exc:
        db.session.rollback()
        flash(str(exc), "warning")
        return redirect(url_for("admin.email_center"))
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception(
            "Permanent customer deletion failed; transaction rolled back"
        )
        flash(
            "Permanent deletion failed and was rolled back. Check the server log for details.",
            "error",
        )
        return redirect(url_for("admin.email_center"))

    failed_proof_deletes = 0
    for path in result["proof_paths"]:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            failed_proof_deletes += 1
            current_app.logger.exception(
                "Could not remove a payment proof file after permanent customer deletion"
            )

    deleted_rows = sum(result["counts"].values())
    message = (
        f"Permanent deletion completed: {deleted_rows} related database record(s) were removed. "
        "This covers the application database and configured payment-proof storage only; "
        "copies held by email/payment providers, backups, logs, or previously downloaded exports "
        "must be handled separately."
    )
    if failed_proof_deletes:
        message += (
            f" {failed_proof_deletes} payment proof file(s) could not be removed; "
            "check the server log."
        )
        flash(message, "warning")
    else:
        flash(message, "success")
    return redirect(url_for("admin.email_center"))


@admin_bp.before_request
def require_admin_identity():
    if (
        request.endpoint != "admin.login"
        and current_user.is_authenticated
        and not isinstance(current_user._get_current_object(), AdminUser)
    ):
        from flask import abort
        abort(403)
    if (
        request.endpoint not in {"admin.login", "admin.logout"}
        and isinstance(current_user._get_current_object(), AdminUser)
        and current_user.role == "support_agent"
    ):
        from flask import abort
        abort(403)

IMAGE_SIGNATURES = {
    "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "webp": (b"RIFF",),
    "gif": (b"GIF87a", b"GIF89a"),
    "svg": (b"<svg", b"<?xml"),
}
IMAGE_CONTENT_MISMATCH_ERROR = "The file contents do not match a supported image type."

def submitted_variant_form_rows(form):
    fields = ("size", "color", "style", "material", "pack_size", "sku", "price", "previous_price", "unit_cost", "stock_quantity", "low_stock_threshold", "active", "image_id", "image_url", "description_override_html")
    columns = {field: form.getlist(f"variant_{field}") for field in fields}
    row_count = max((len(values) for values in columns.values()), default=0)
    return [{field: (columns[field][index] if index < len(columns[field]) else "") for field in fields} for index in range(row_count)]


def product_variant_form_rows(product, variant_details=None):
    if not product:
        return []
    variant_details = variant_details or {}
    return [{
        "size": variant.size or "", "color": variant.color or "", "style": variant.style or "",
        "material": variant.material or "", "pack_size": variant.pack_size or "", "sku": variant.sku or "",
        "price": f"{(variant.price_cents if variant.price_cents is not None else variant.effective_price_cents) / 100:.2f}" if variant.effective_price_cents is not None else "",
        "previous_price": f"{variant.previous_price_cents / 100:.2f}" if variant.previous_price_cents is not None else "",
        "unit_cost": f"{variant.unit_cost_cents / 100:.2f}" if variant.unit_cost_cents is not None else "",
        "stock_quantity": str(variant.stock_quantity or 0),
        "low_stock_threshold": str(variant.low_stock_threshold or 0), "active": variant.active,
        "image_id": str(variant.image_id or ""),
        "image_url": "",
        "description_override_html": variant_details.get(variant.id).description_override_html
        if variant.id in variant_details else "",
    } for variant in product.variants]


def parse_product_details_form(form):
    from app.services.product_content import sanitize_product_html

    def lines(name, *, limit=40, length=500):
        return [value.strip()[:length] for value in form.get(name, "").splitlines() if value.strip()][:limit]

    specifications = []
    seen_specifications = set()
    for line in lines("specifications", limit=60, length=600):
        if "|" not in line:
            raise ValueError("Enter each specification as a name, a vertical bar, and a value.")
        name, value = (part.strip() for part in line.split("|", 1))
        if not name or not value:
            raise ValueError("Each specification needs both a name and a value.")
        if name.casefold() in seen_specifications:
            raise ValueError(f"Duplicate specification name: {name}.")
        seen_specifications.add(name.casefold())
        specifications.append({"name": name[:100], "value": value[:500]})

    return {
        "brand": form.get("brand", "").strip()[:120],
        "model": form.get("model", "").strip()[:120],
        "introduction": form.get("introduction", "").strip()[:2000],
        "detailed_description_html": sanitize_product_html(form.get("detailed_description_html", ""))[:50000],
        "key_features": lines("key_features", limit=40, length=500),
        "specifications": specifications,
        "box_contents": lines("box_contents", limit=40, length=500),
        "manufacturer": form.get("manufacturer", "").strip()[:160],
        "warranty_period": form.get("warranty_period", "").strip()[:120],
        "warranty_type": form.get("warranty_type", "").strip()[:120],
        "care_instructions": form.get("care_instructions", "").strip()[:4000],
        "additional_information": form.get("additional_information", "").strip()[:4000],
        "delivery_note": form.get("delivery_note", "").strip()[:1000],
        "returns_note": form.get("returns_note", "").strip()[:1000],
        "seo_title": form.get("seo_title", "").strip()[:180],
        "seo_description": form.get("seo_description", "").strip()[:320],
    }


def product_content_section_form_rows(content_sections):
    return [{
        "title": section.title,
        "body_text": section.body_text,
        "image_id": str(section.image_id or ""),
        "image_alt": section.image_alt,
        "image_caption": section.image_caption,
        "image_position": section.image_position,
    } for section in content_sections]


def submitted_product_content_section_rows(form):
    fields = ("title", "body_text", "image_id", "image_alt", "image_caption", "image_position")
    columns = {field: form.getlist(f"content_section_{field}") for field in fields}
    row_count = max((len(values) for values in columns.values()), default=0)
    return [
        {
            field: columns[field][index] if index < len(columns[field]) else ""
            for field in fields
        }
        for index in range(row_count)
    ]


def parse_product_content_sections(form, product, uploaded_image_rows=()):
    image_by_id = {image.id: image for image in product.images} if product.id else {}
    uploaded_image_rows = set(uploaded_image_rows)
    rows = []
    for index, row in enumerate(submitted_product_content_section_rows(form)):
        title = row["title"].strip()[:160]
        body_text = row["body_text"].strip()[:4000]
        raw_image_id = row["image_id"].strip()
        image_id = int(raw_image_id) if raw_image_id else None
        has_uploaded_image = index in uploaded_image_rows
        if image_id is not None and has_uploaded_image:
            raise ValueError("Choose an existing gallery image or upload a new image, not both.")
        if image_id is not None and image_id not in image_by_id:
            raise ValueError("Choose a description image from this product's gallery.")
        if not body_text and image_id is None and not has_uploaded_image:
            if title or row["image_alt"].strip() or row["image_caption"].strip():
                raise ValueError("Each product story section needs text or a gallery image.")
            continue
        if not title:
            raise ValueError("Add a heading to each product story section.")
        image_position = row["image_position"].strip() or "left"
        if image_position not in {"left", "right", "full"}:
            raise ValueError("Choose left, right, or full-width placement for each product story image.")
        image_alt = row["image_alt"].strip()[:255]
        if not image_alt and image_id:
            image_alt = image_by_id[image_id].alt_text or f"{product.name} product detail"
        elif not image_alt and has_uploaded_image:
            image_alt = f"{product.name} product detail image"
        rows.append({
            "title": title,
            "body_text": body_text,
            "image_id": image_id,
            "image_alt": image_alt if image_id or has_uploaded_image else "",
            "image_caption": row["image_caption"].strip()[:300] if image_id or has_uploaded_image else "",
            "image_position": image_position,
            "sort_order": len(rows),
            "image_upload_index": index if has_uploaded_image else None,
        })
        if len(rows) > 20:
            raise ValueError("A product can have up to 20 story sections.")
    return rows


def parse_variant_rows(raw_text, product):
    rows = []
    seen = set()
    for line in (raw_text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [part.strip() for part in line.split("|")]
        while len(parts) < 9:
            parts.append("")
        size, color, style, sku, price, cost, stock, active, previous_price = parts[:9]
        key = (size.casefold(), color.casefold(), style.casefold(), "", "")
        if key in seen:
            raise ValueError(f"Duplicate variant row: {line}")
        seen.add(key)
        if sku:
            duplicate_sku = ProductVariant.query.filter(ProductVariant.sku == sku)
            if product.id:
                duplicate_sku = duplicate_sku.filter(ProductVariant.product_id != product.id)
            if duplicate_sku.first():
                raise ValueError(f"Variant SKU {sku} already belongs to another product.")
        rows.append({
            "size": size[:50],
            "color": color[:50],
            "style": style[:80],
            "material": "",
            "pack_size": "",
            "sku": sku[:80],
            "price_cents": parse_money(price) if price else None,
            "previous_price_cents": parse_money(previous_price) if previous_price else None,
            "unit_cost_cents": parse_money(cost) if cost else None,
            "stock_quantity": max(0, int(stock or 0)),
            "active": active.lower() not in {"no", "false", "0", "inactive"},
            "image_id": None,
            "structured": False,
        })
    return rows

def parse_variant_form_rows(form, product):
    fields = ("size", "color", "style", "material", "pack_size", "sku", "price", "previous_price", "unit_cost", "stock_quantity", "low_stock_threshold", "active", "image_id", "image_url", "description_override_html")
    columns = {field: form.getlist(f"variant_{field}") for field in fields}
    row_count = max((len(values) for values in columns.values()), default=0)
    rows = []
    seen = set()
    seen_skus = set()
    product_image_ids = {image.id for image in product.images} if product.id else set()
    for index in range(row_count):
        value = lambda field: columns[field][index].strip() if index < len(columns[field]) else ""
        size, color, style = value("size")[:50], value("color")[:50], value("style")[:80]
        material, pack_size = value("material")[:80], value("pack_size")[:80]
        sku = value("sku")[:80]
        raw_price, raw_previous_price = value("price"), value("previous_price")
        raw_cost, raw_stock = value("unit_cost"), value("stock_quantity")
        raw_low_stock_threshold = value("low_stock_threshold")
        raw_image_id = value("image_id")
        image_url = value("image_url")[:2000]
        active = value("active") not in {"", "0", "false", "off", "inactive"}
        raw_description_override = value("description_override_html")
        if not any((size, color, style, material, pack_size, sku, raw_price, raw_previous_price, raw_cost, raw_image_id, image_url, raw_description_override)) and not int(raw_stock or 0):
            continue
        key = tuple(part.casefold() for part in (size, color, style, material, pack_size))
        if key in seen:
            raise ValueError("Each variant must have a unique combination of size, colour, style, material, and pack size.")
        seen.add(key)
        if sku:
            if sku.casefold() in seen_skus:
                raise ValueError(f"Variant SKU {sku} appears more than once in this product.")
            seen_skus.add(sku.casefold())
            duplicate_sku = ProductVariant.query.filter(ProductVariant.sku == sku)
            if product.id:
                duplicate_sku = duplicate_sku.filter(ProductVariant.product_id != product.id)
            if duplicate_sku.first():
                raise ValueError(f"Variant SKU {sku} already belongs to another product.")
        image_id = int(raw_image_id) if raw_image_id else None
        if image_id and image_id not in product_image_ids:
            raise ValueError("Choose a product image from this product's gallery for each variant.")
        if image_id and image_url:
            raise ValueError("Choose a gallery image, upload an image, or paste a Cloudinary URL for each variant—not more than one.")
        rows.append({
            "size": size, "color": color, "style": style, "material": material, "pack_size": pack_size,
            "sku": sku, "price_cents": parse_money(raw_price) if raw_price else None,
            "previous_price_cents": parse_money(raw_previous_price) if raw_previous_price else None,
            "unit_cost_cents": parse_money(raw_cost) if raw_cost else None,
            "stock_quantity": max(0, int(raw_stock or 0)),
            "low_stock_threshold": max(0, int(raw_low_stock_threshold or product.low_stock_threshold or 0)),
            "active": active, "_form_index": index,
            "image_id": image_id, "structured": True,
            "image_url": image_url, "image_source_present": bool(image_url),
            "description_override_html": sanitize_product_html(raw_description_override)[:12000],
        })
    return rows

def sync_product_variants(product, raw_text_or_rows):
    rows = parse_variant_rows(raw_text_or_rows, product) if isinstance(raw_text_or_rows, str) else raw_text_or_rows
    keep_ids = set()
    matched_ids = set()
    synced_variants = []
    for index, row in enumerate(rows):
        variant = None
        candidates = [candidate for candidate in product.variants if candidate.id and candidate.id not in matched_ids]
        for candidate in candidates:
            if (candidate.size or "") == row["size"] and (candidate.color or "") == row["color"] and (candidate.style or "") == row["style"] and (candidate.material or "") == row.get("material", "") and (candidate.pack_size or "") == row.get("pack_size", "") and (candidate.sku or "") == row["sku"]:
                variant = candidate
                break
        if not variant and row["sku"]:
            variant = next((candidate for candidate in candidates if (candidate.sku or "") == row["sku"]), None)
        if not variant and candidates:
            variant = candidates[0]
        if not variant:
            variant = ProductVariant(product=product)
            db.session.add(variant)
        variant.size = row["size"]
        variant.color = row["color"]
        variant.style = row["style"]
        variant.material = row.get("material", "")
        variant.pack_size = row.get("pack_size", "")
        variant.sku = row["sku"]
        variant.price_cents = row["price_cents"]
        variant.previous_price_cents = row.get("previous_price_cents")
        variant.unit_cost_cents = row["unit_cost_cents"]
        variant.stock_quantity = row["stock_quantity"]
        variant.low_stock_threshold = row.get("low_stock_threshold", product.low_stock_threshold)
        variant.active = row["active"]
        variant.sort_order = index
        if row.get("structured") and (row.get("image_id") is not None or not row.get("image_source_present")):
            variant.image_id = row.get("image_id")
        keep_ids.add(variant.id)
        if variant.id:
            matched_ids.add(variant.id)
        synced_variants.append(variant)
    for variant in list(product.variants):
        if variant.id and variant.id not in keep_ids and not variant.reserved_quantity:
            db.session.delete(variant)
        elif variant.id and variant.id not in keep_ids:
            variant.active = False
    return synced_variants

def slugify(value):
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value.lower()).strip("-")
    return value or "item"

def unique_slug(name, product_id=None):
    base = slugify(name)
    slug = base
    i = 2
    while True:
        query = Product.query.filter_by(slug=slug)
        if product_id:
            query = query.filter(Product.id != product_id)
        if not query.first():
            return slug
        slug = f"{base}-{i}"
        i += 1

def image_extension(filename):
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

def looks_like_image(data, ext):
    signatures = IMAGE_SIGNATURES.get(ext, ())
    if ext == "webp":
        return len(data) > 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP"
    probe = data.lstrip()[:16].lower() if ext == "svg" else data[:16]
    return any(probe.startswith(sig.lower() if ext == "svg" else sig) for sig in signatures)

def detect_image_extension_from_bytes(data):
    for extension in ("jpg", "png", "webp", "gif"):
        if (
            extension in current_app.config["ALLOWED_IMAGE_EXTENSIONS"]
            and looks_like_image(data, extension)
        ):
            return extension
    return None

def validate_image_bytes(filename, data):
    ext = image_extension(filename)
    allowed = current_app.config["ALLOWED_IMAGE_EXTENSIONS"]
    if ext not in allowed:
        return None, "Unsupported image type. Use jpg, jpeg, png, webp, or gif."
    if not data:
        return None, "Image file is empty."
    if len(data) > current_app.config["MAX_CONTENT_LENGTH"]:
        return None, "Image is too large."
    if not looks_like_image(data, ext):
        return None, IMAGE_CONTENT_MISMATCH_ERROR
    return ext, None


def validate_uploaded_image_bytes(filename, data):
    extension, error = validate_image_bytes(filename, data)
    if error == IMAGE_CONTENT_MISMATCH_ERROR:
        detected_extension = detect_image_extension_from_bytes(data)
        if detected_extension:
            return detected_extension, None
    return extension, error


def validate_storefront_banner_image_bytes(filename, data):
    return validate_uploaded_image_bytes(filename, data)


def store_admin_image_upload(data, original_filename, storage_prefix, fallback_filename):
    safe_name = secure_filename(original_filename) or fallback_filename
    if cloudinary_configured():
        safe_stem = Path(safe_name).stem[:60] or "image"
        public_id = f"fity/{storage_prefix}/{uuid4().hex}-{safe_stem}"
        upload_image_bytes(data, public_id)
        return {
            "filename": safe_name[:255],
            "storage_backend": "cloudinary",
            "cloudinary_public_id": public_id,
            "local_path": None,
        }

    filename = f"{uuid4().hex}-{safe_name}"[:255]
    upload_folder = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    upload_folder.mkdir(parents=True, exist_ok=True)
    target = (upload_folder / filename).resolve()
    if target.parent != upload_folder:
        raise ValueError("Invalid image filename.")
    try:
        target.write_bytes(data)
    except OSError:
        if target.is_file():
            try:
                target.unlink(missing_ok=True)
            except OSError:
                current_app.logger.warning(
                    "Could not remove partial local admin image upload %s", target
                )
        raise
    return {
        "filename": filename,
        "storage_backend": "local",
        "cloudinary_public_id": None,
        "local_path": target,
    }


def cleanup_admin_image_upload(cloudinary_id, local_path, description):
    if cloudinary_id:
        try:
            delete_cloudinary_asset(cloudinary_id)
        except ImageStorageError:
            current_app.logger.warning(
                "Could not delete %s asset %s", description, cloudinary_id
            )
    if local_path and local_path.is_file():
        try:
            local_path.unlink(missing_ok=True)
        except OSError:
            current_app.logger.warning(
                "Could not remove local %s file %s", description, local_path
            )


def is_public_image_url(url):
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    try:
        addresses = socket.getaddrinfo(parsed.hostname, None)
        for address in addresses:
            ip = ipaddress.ip_address(address[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False
    except OSError:
        return False
    return True

def append_product_image(product, filename, alt_text, cloudinary_id=None):
    is_primary = not bool(product.images)
    image = ProductImage(
        filename=filename,
        storage_backend="cloudinary" if cloudinary_id else "local",
        cloudinary_public_id=cloudinary_id,
        alt_text=alt_text[:255] or f"{product.name} image",
        sort_order=len(product.images),
        is_primary=is_primary,
    )
    product.images.append(image)
    return image


def append_cloudinary_image(product, original_filename, data, alt_text, prefix="products"):
    content_hash = image_content_hash(data)
    existing = next(
        (image for image in product.images if product_image_content_hash(image) == content_hash),
        None,
    )
    if existing:
        return existing
    public_id = cloudinary_public_id(product, original_filename, prefix=prefix, content_hash=content_hash)
    upload_image_bytes(data, public_id)
    safe = secure_filename(original_filename) or "product-image"
    return append_product_image(product, safe[:255], alt_text, cloudinary_id=public_id)


def save_image_from_url(url, product):
    url = (url or "").strip()
    if not url:
        return None
    if not cloudinary_configured():
        flash("Cloudinary is not configured. Set the Cloudinary environment variables before importing product images.", "error")
        return None
    if not is_public_image_url(url):
        flash("Online image URL must be a public http(s) image address.", "error")
        return None
    parsed = urlparse(url)
    original_name = Path(parsed.path).name or "online-product.jpg"
    ext = image_extension(original_name) or "jpg"
    if ext not in current_app.config["ALLOWED_IMAGE_EXTENSIONS"]:
        flash("Online image URL must end with jpg, jpeg, png, webp, or gif.", "error")
        return None
    request_obj = urllib.request.Request(url, headers={"User-Agent": "FITY-image-import/1.0"})
    try:
        with urllib.request.urlopen(request_obj, timeout=8) as response:
            content_type = response.headers.get("Content-Type", "")
            if not content_type.startswith("image/"):
                flash("Online image URL did not return an image.", "error")
                return None
            data = response.read(current_app.config["MAX_CONTENT_LENGTH"] + 1)
    except OSError:
        flash("Could not download the online image. Try uploading the file instead.", "error")
        return None
    ext, error = validate_image_bytes(original_name, data)
    if error:
        flash(error, "error")
        return None
    try:
        return append_cloudinary_image(product, original_name, data, f"{product.name} product image", prefix="imports")
    except ImageStorageError as exc:
        current_app.logger.warning("Could not import product image to Cloudinary: %s", exc)
        flash(str(exc), "error")
        return None


def save_images(files, product):
    files = [file for file in files if file and file.filename]
    if files and not cloudinary_configured():
        flash("Cloudinary is not configured. Set the Cloudinary environment variables before uploading product images.", "error")
        return
    for file in files:
        data = file.read(current_app.config["MAX_CONTENT_LENGTH"] + 1)
        file.stream.seek(0)
        ext, error = validate_uploaded_image_bytes(file.filename, data)
        if error:
            flash(f"Skipped {file.filename}: {error}", "warning")
            continue
        try:
            append_cloudinary_image(product, file.filename, data, f"{product.name} image")
        except ImageStorageError as exc:
            current_app.logger.warning("Could not upload product image to Cloudinary: %s", exc)
            flash(f"Skipped {file.filename}: {exc}", "error")


def save_variant_image(file, product):
    if not file or not file.filename:
        return None
    if not cloudinary_configured():
        flash("Cloudinary is not configured, so the variant image was not uploaded.", "error")
        return None
    data = file.read(current_app.config["MAX_CONTENT_LENGTH"] + 1)
    file.stream.seek(0)
    _, error = validate_uploaded_image_bytes(file.filename, data)
    if error:
        flash(f"Variant image skipped: {error}", "error")
        return None
    try:
        image = append_cloudinary_image(product, file.filename, data, f"{product.name} variant image", prefix="variants")
        db.session.flush()
        return image
    except ImageStorageError as exc:
        current_app.logger.warning("Could not upload variant image to Cloudinary: %s", exc)
        flash(f"Variant image upload failed: {exc}", "error")
        return None


def save_product_story_image(file, product, alt_text):
    if not file or not file.filename:
        return None
    if not cloudinary_configured():
        flash("Cloudinary is not configured, so the product story image was not uploaded.", "error")
        return None
    data = file.read(current_app.config["MAX_CONTENT_LENGTH"] + 1)
    file.stream.seek(0)
    _, error = validate_uploaded_image_bytes(file.filename, data)
    if error:
        flash(f"Product story image skipped: {error}", "error")
        return None
    try:
        image = append_cloudinary_image(
            product,
            file.filename,
            data,
            alt_text or f"{product.name} product detail image",
        )
        db.session.flush()
        return image
    except ImageStorageError as exc:
        current_app.logger.warning("Could not upload product story image to Cloudinary: %s", exc)
        flash(f"Product story image upload failed: {exc}", "error")
        return None


def remove_image_file(filename):
    if not filename or filename.startswith("sample-"):
        return
    path = Path(current_app.config["UPLOAD_FOLDER"]) / filename
    try:
        if path.resolve().parent == Path(current_app.config["UPLOAD_FOLDER"]).resolve() and path.exists():
            path.unlink()
    except OSError:
        current_app.logger.warning("Could not delete uploaded image %s", filename)


def remove_product_image_asset(image):
    if image.cloudinary_public_id:
        delete_cloudinary_asset(image.cloudinary_public_id)
    else:
        remove_image_file(image.filename)


def cloudinary_public_id_from_input(value):
    value = (value or "").strip()
    if not value:
        return ""
    parsed = urlparse(value)
    if parsed.scheme and parsed.netloc:
        marker = "/image/upload/"
        if marker not in parsed.path:
            raise ValueError("Paste a Cloudinary image URL or public ID.")
        value = unquote(parsed.path.split(marker, 1)[1]).lstrip("/")
    value = value.split("?", 1)[0].strip().strip("/")
    parts = [part for part in value.split("/") if part]
    while parts and (parts[0].startswith("c_") or parts[0].startswith("w_") or parts[0].startswith("q_") or parts[0].startswith("f_")):
        parts.pop(0)
    if parts and re.fullmatch(r"v\d+", parts[0]):
        parts.pop(0)
    value = "/".join(parts)
    if not value:
        raise ValueError("Paste a Cloudinary image URL or public ID.")
    if "." in value.rsplit("/", 1)[-1]:
        stem, ext = value.rsplit(".", 1)
        if ext.lower() in current_app.config["ALLOWED_IMAGE_EXTENSIONS"]:
            value = stem
    if "/" not in value and len(value) < 3:
        raise ValueError("Cloudinary public ID looks too short.")
    return value
@admin_bp.route("/login", methods=["GET", "POST"])
def login():
    next_url = (request.values.get("next") or "").strip()
    parsed_next = urlparse(next_url)
    if (
        not next_url
        or parsed_next.scheme
        or parsed_next.netloc
        or not parsed_next.path.startswith("/admin/")
        or "\\" in parsed_next.path
    ):
        next_url = ""
    if isinstance(current_user._get_current_object(), AdminUser):
        destination = (
            url_for("support_admin.dashboard")
            if current_user.role == "support_agent"
            else next_url or url_for("admin.dashboard")
        )
        return redirect(destination)
    if next_url and (
        parsed_next.path == "/admin/support"
        or parsed_next.path.startswith("/admin/support/")
    ):
        return redirect(url_for("support_agents.agent_login", next=next_url))
    if request.method == "POST":
        login_identifier = request.form.get("username", "").strip()
        user = AdminUser.query.filter(
            or_(
                func.lower(AdminUser.username) == login_identifier.lower(),
                func.lower(AdminUser.email) == login_identifier.lower(),
            )
        ).first()
        if user and user.failed_logins >= 8:
            flash("Too many failed login attempts. Reset the password from the server.", "error")
        elif (
            user
            and user.active
            and (user.role != "support_agent" or user.deleted_at is None)
            and check_password_hash(user.password_hash, request.form.get("password", ""))
        ):
            user.failed_logins = 0
            db.session.commit()
            if user.role == "support_agent":
                flash("Support team members sign in at /support.", "info")
                return redirect(url_for("support_agents.agent_login"))
            login_user(user)
            destination = (
                url_for("support_admin.dashboard")
                if user.role == "support_agent"
                else next_url or url_for("admin.dashboard")
            )
            return redirect(destination)
        else:
            if user:
                user.failed_logins += 1
                db.session.commit()
            flash("Invalid username or password.", "error")
    return render_template("admin/login.html", title="Admin login", next_url=next_url)

@admin_bp.post("/logout")
@login_required
def logout():
    is_support_agent = (
        isinstance(current_user._get_current_object(), AdminUser)
        and current_user.role == "support_agent"
    )
    logout_user()
    flash("You have signed out.", "success")
    return redirect(
        url_for("support_agents.agent_login")
        if is_support_agent
        else url_for("admin.login")
    )

@admin_bp.route("/")
@login_required
def dashboard():
    summary = sales_summary()
    mpesa_attempts = PaymentAttempt.query.filter(
        PaymentAttempt.payment_method.in_(("Daraja STK Push", "Manual M-Pesa"))
    )
    mpesa_total = mpesa_attempts.count()
    mpesa_successful = mpesa_attempts.filter(PaymentAttempt.status == "verified").count()
    mpesa_failed = mpesa_attempts.filter(
        PaymentAttempt.status.in_(("failed", "cancelled"))
    ).count()
    mpesa_revenue_cents = db.session.query(
        func.coalesce(func.sum(PaymentTransaction.amount_cents), 0)
    ).filter(
        PaymentTransaction.status == "verified",
    ).scalar() or 0
    mpesa_summary = {
        "total": mpesa_total,
        "successful": mpesa_successful,
        "failed": mpesa_failed,
        "pending": max(0, mpesa_total - mpesa_successful - mpesa_failed),
        "revenue_cents": mpesa_revenue_cents,
    }
    stats = {
        "products": Product.query.count(),
        "active": Product.query.filter_by(active=True).count(),
        "low_stock": low_stock_products(),
        "out_stock": len([product for product in Product.query.filter(Product.active.is_(True)).all() if product.display_stock_quantity <= 0]),
        "pending_suggestions": ProductSuggestion.query.filter_by(status="pending").count(),
        "pending_enquiries": ProductEnquiry.query.filter_by(status="pending").count(),
        "pending_alerts": RestockAlert.query.filter_by(status="pending").count(),
    }
    return render_template("admin/dashboard.html", title="M-PESA Analytics Dashboard", products=stats["products"], orders=Order.query.count(), low_stock=stats["low_stock"], summary=summary, mpesa_summary=mpesa_summary, inventory_stats=stats, suggestions=ProductSuggestion.query.count())

@admin_bp.route("/products")
@login_required
def products():
    q = request.args.get("q", "").strip()
    category_id = request.args.get("category_id", "").strip()
    status = request.args.get("status", "").strip()
    query = Product.query.join(Category)
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Product.name.ilike(like), Product.sku.ilike(like), Product.description.ilike(like)))
    if category_id:
        query = query.filter(Product.category_id == int(category_id))
    if status == "active":
        query = query.filter(Product.active.is_(True))
    elif status == "inactive":
        query = query.filter(Product.active.is_(False))
    products = query.order_by(Product.updated_at.desc()).all()
    if status == "low":
        products = [product for product in products if product.display_stock_quantity <= product.low_stock_threshold]
    elif status == "out":
        products = [product for product in products if product.display_stock_quantity <= 0]
    low_count = len(low_stock_products())
    stats = {
        "total": Product.query.count(),
        "active": Product.query.filter(Product.active.is_(True)).count(),
        "low": low_count,
        "out": len([product for product in Product.query.filter(Product.active.is_(True)).all() if product.display_stock_quantity <= 0]),
    }
    categories = Category.query.order_by(Category.name).all()
    return render_template("admin/products.html", title="Products", products=products, categories=categories, q=q, category_id=category_id, status=status, stats=stats)


@admin_bp.post("/products/<int:product_id>/premium")
@login_required
def toggle_premium(product_id):
    product = Product.query.get_or_404(product_id)
    product.featured = not product.featured
    try:
        db.session.commit()
    except SQLAlchemyError as exc:
        db.session.rollback()
        current_app.logger.error("premium_toggle_failed product_id=%s error_type=%s", product_id, type(exc).__name__)
        flash("Premium status could not be updated.", "error")
    else:
        flash(
            "Product added to Premium." if product.featured else "Product removed from Premium.",
            "success",
        )
    return redirect(url_for("admin.products"))


@admin_bp.route("/mamba-collection", methods=["GET", "POST"])
@login_required
def mamba_collection():
    schema_ready = mamba_collection_schema_ready()
    if not schema_ready:
        if request.method == "POST":
            flash("Mamba collection storage is not installed yet. Run the mamba collection schema migration, then try again.", "error")
            return redirect(url_for("admin.mamba_collection"))
        return render_template(
            "admin/mamba_collection.html", title="Mamba collection", schema_ready=False,
            products=[], selected_ids=set(), position_by_id={},
        )

    collection = MambaCollection.query.order_by(MambaCollection.id.asc()).first()
    if request.method == "POST":
        try:
            requested_ids = list(dict.fromkeys(int(raw_id) for raw_id in request.form.getlist("product_ids") if raw_id.isdigit()))
            eligible_products = Product.query.join(Category).filter(
                Product.id.in_(requested_ids or [-1]), Product.active.is_(True),
                Category.name.in_(MAMBA_CATEGORY_NAMES),
            ).all()
            eligible_by_id = {product.id: product for product in eligible_products}
            requested_ids = [product_id for product_id in requested_ids if product_id in eligible_by_id]
            original_order = {product_id: index for index, product_id in enumerate(requested_ids)}
            def collection_order(product_id):
                try:
                    position = int(request.form.get(f"position_{product_id}") or 0)
                except (TypeError, ValueError):
                    position = 0
                return (position if position > 0 else 1000000, original_order[product_id])
            requested_ids.sort(key=collection_order)
            if not collection:
                collection = MambaCollection()
                db.session.add(collection)
                db.session.flush()
            MambaCollectionItem.query.delete(synchronize_session=False)
            for position, product_id in enumerate(requested_ids, start=1):
                db.session.add(MambaCollectionItem(product_id=product_id, sort_order=position))
            collection.is_configured = True
            db.session.commit()
            flash(f"Mamba collection saved with {len(requested_ids)} product(s).", "success")
        except Exception:
            db.session.rollback()
            flash("The Mamba collection could not be saved. Please review the selected products and try again.", "error")
        return redirect(url_for("admin.mamba_collection"))

    products = Product.query.join(Category).filter(
        Category.name.in_(MAMBA_CATEGORY_NAMES),
    ).order_by(Category.name.asc(), Product.name.asc(), Product.id.asc()).all()
    selected_items = MambaCollectionItem.query.order_by(MambaCollectionItem.sort_order.asc(), MambaCollectionItem.id.asc()).all()
    selected_ids = {item.product_id for item in selected_items}
    position_by_id = {item.product_id: index for index, item in enumerate(selected_items, start=1)}
    return render_template(
        "admin/mamba_collection.html", title="Mamba collection", schema_ready=True,
        products=products, selected_ids=selected_ids, position_by_id=position_by_id,
    )


@admin_bp.get("/home-category-cards")
@login_required
def home_category_cards():
    cards = get_home_category_cards()
    categories = (
        Category.query.join(Product)
        .filter(Product.active.is_(True))
        .distinct()
        .order_by(Category.name.asc())
        .all()
    )
    products = (
        Product.query.join(Category)
        .filter(Product.active.is_(True))
        .order_by(Category.name.asc(), Product.name.asc(), Product.id.asc())
        .all()
    )
    return render_template(
        "admin/home_category_cards.html",
        title="Homepage category cards",
        schema_ready=home_category_card_schema_ready(),
        cards=cards,
        products=products,
        categories=categories,
        reorder_url=url_for("admin.reorder_home_category_cards"),
        image_offset_x_max=HOME_CATEGORY_CARD_IMAGE_OFFSET_X_MAX,
        image_offset_y_max=HOME_CATEGORY_CARD_IMAGE_OFFSET_Y_MAX,
        image_scale_min=HOME_CATEGORY_CARD_IMAGE_SCALE_MIN,
        image_scale_max=HOME_CATEGORY_CARD_IMAGE_SCALE_MAX,
        image_scale_default=HOME_CATEGORY_CARD_IMAGE_SCALE_DEFAULT,
    )


def _resolve_home_category_card_destination(target_value):
    try:
        target_type, raw_target_id = (target_value or "").strip().split(":", 1)
        target_id = int(raw_target_id)
    except (ValueError, TypeError):
        return None, "Choose a valid product or category destination."

    if target_type == "category":
        category = (
            Category.query.filter_by(id=target_id)
            .filter(Category.products.any(Product.active.is_(True)))
            .first()
        )
        if category:
            return {
                "type": "category",
                "category_id": category.id,
                "product_id": None,
            }, None
        return None, "Choose an active product category for this card."
    if target_type == "product":
        product = Product.query.filter_by(id=target_id, active=True).first()
        if product:
            return {
                "type": "product",
                "category_id": product.category_id,
                "product_id": product.id,
            }, None
        return None, "Choose an active product for this card."
    return None, "Choose a valid product or category destination."


def _persist_home_category_card_order(card_keys, cards_by_key=None):
    if cards_by_key is None:
        cards_by_key = {
            card["card_key"]: card for card in get_home_category_cards()
        }
    for sort_order, card_key in enumerate(card_keys):
        card = cards_by_key[card_key]
        customization = card["customization"]
        if card["card_type"] == "category" and customization is None:
            category = card["category"]
            customization = HomeCategoryCard(
                category_id=category.id,
                destination_type="category",
                destination_category_id=category.id,
            )
            card["customization"] = customization
            db.session.add(customization)
        customization.sort_order = sort_order


def _parse_home_category_card_image_scale():
    try:
        scale = int(
            request.form.get(
                "image_scale", str(HOME_CATEGORY_CARD_IMAGE_SCALE_DEFAULT)
            )
        )
    except (TypeError, ValueError):
        return None
    return max(
        HOME_CATEGORY_CARD_IMAGE_SCALE_MIN,
        min(HOME_CATEGORY_CARD_IMAGE_SCALE_MAX, scale),
    )


def _parse_home_category_card_image_offset(value):
    try:
        offset = float(value)
    except (TypeError, ValueError):
        raise ValueError from None
    if not math.isfinite(offset):
        raise ValueError
    return int(round(offset))


@admin_bp.post("/home-category-cards/<int:category_id>")
@login_required
def save_home_category_card(category_id):
    if not home_category_card_schema_ready():
        flash(
            "Homepage category-card storage is unavailable. Run "
            "`flask --app manage:app migrate-home-category-cards`, then try again.",
            "error",
        )
        return redirect(url_for("admin.home_category_cards"))

    category = (
        Category.query.filter_by(id=category_id)
        .filter(Category.products.any(Product.active.is_(True)))
        .first()
    )
    if not category:
        flash("That active product category could not be found.", "error")
        return redirect(url_for("admin.home_category_cards"))

    customization = HomeCategoryCard.query.filter_by(category_id=category.id).first()
    if request.form.get("remove_image") == "1":
        if not customization or not (
            customization.filename or customization.cloudinary_public_id
        ):
            flash(f"No custom image is set for {category.name}.", "info")
            return redirect(url_for("admin.home_category_cards"))
        old_cloudinary_id = customization.cloudinary_public_id
        old_local_path = legacy_local_image_path(customization)
        customization.filename = ""
        customization.storage_backend = "local"
        customization.cloudinary_public_id = None
        try:
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            current_app.logger.warning(
                "Could not remove homepage category image for %s (%s).",
                category.id,
                type(exc).__name__,
            )
            flash("The custom category image could not be removed.", "error")
            return redirect(url_for("admin.home_category_cards"))
        cleanup_admin_image_upload(
            old_cloudinary_id, old_local_path, f"homepage category image {category.id}"
        )
        flash(f"{category.name} will use its product image again.", "success")
        return redirect(url_for("admin.home_category_cards"))

    target_value = (request.form.get("destination") or "").strip()
    display_name = (request.form.get("display_name") or "").strip()
    if len(display_name) > 100:
        flash("The card name must be 100 characters or fewer.", "error")
        return redirect(url_for("admin.home_category_cards"))
    try:
        image_offset_x = _parse_home_category_card_image_offset(
            request.form.get("image_offset_x", "0")
        )
        image_offset_y = _parse_home_category_card_image_offset(
            request.form.get("image_offset_y", "0")
        )
    except (TypeError, ValueError):
        flash("The image position must use valid numeric offsets.", "error")
        return redirect(url_for("admin.home_category_cards"))
    image_offset_x = max(
        -HOME_CATEGORY_CARD_IMAGE_OFFSET_X_MAX,
        min(HOME_CATEGORY_CARD_IMAGE_OFFSET_X_MAX, image_offset_x),
    )
    image_offset_y = max(
        -HOME_CATEGORY_CARD_IMAGE_OFFSET_Y_MAX,
        min(HOME_CATEGORY_CARD_IMAGE_OFFSET_Y_MAX, image_offset_y),
    )
    image_scale = _parse_home_category_card_image_scale()
    if image_scale is None:
        flash("The image size must be a whole-number percentage.", "error")
        return redirect(url_for("admin.home_category_cards"))
    try:
        target_type, raw_target_id = target_value.split(":", 1)
        target_id = int(raw_target_id)
    except (ValueError, TypeError):
        flash("Choose a valid product or category destination.", "error")
        return redirect(url_for("admin.home_category_cards"))

    destination_category_id = None
    destination_product_id = None
    if target_type == "category":
        destination_category = (
            Category.query.filter_by(id=target_id)
            .filter(Category.products.any(Product.active.is_(True)))
            .first()
        )
        if not destination_category:
            flash("Choose an active product category for this card.", "error")
            return redirect(url_for("admin.home_category_cards"))
        destination_category_id = destination_category.id
    elif target_type == "product":
        destination_product = Product.query.filter_by(
            id=target_id, active=True
        ).first()
        if not destination_product:
            flash("Choose an active product for this card.", "error")
            return redirect(url_for("admin.home_category_cards"))
        destination_category_id = destination_product.category_id
        destination_product_id = destination_product.id
    else:
        flash("Choose a valid product or category destination.", "error")
        return redirect(url_for("admin.home_category_cards"))

    image_file = request.files.get("image")
    uploaded_image = None
    if image_file and image_file.filename:
        data = image_file.read(current_app.config["MAX_CONTENT_LENGTH"] + 1)
        extension, error = validate_image_bytes(image_file.filename, data)
        if error:
            flash(error, "error")
            return redirect(url_for("admin.home_category_cards"))
        try:
            uploaded_image = store_admin_image_upload(
                data,
                image_file.filename,
                f"home-category-cards/category-{category.id}",
                f"category-{category.id}.{extension}",
            )
        except Exception as exc:
            current_app.logger.warning(
                "Homepage category image upload failed for %s (%s).",
                category.id,
                type(exc).__name__,
            )
            flash("The category image could not be uploaded. Check the file and try again.", "error")
            return redirect(url_for("admin.home_category_cards"))

    old_cloudinary_id = customization.cloudinary_public_id if customization else ""
    old_local_path = legacy_local_image_path(customization) if customization else None
    try:
        if customization is None:
            customization = HomeCategoryCard(category_id=category.id)
            db.session.add(customization)
        customization.destination_type = target_type
        customization.destination_category_id = destination_category_id
        customization.destination_product_id = destination_product_id
        customization.display_name = display_name
        customization.image_offset_x = image_offset_x
        customization.image_offset_y = image_offset_y
        customization.image_scale = image_scale
        if uploaded_image:
            customization.filename = uploaded_image["filename"]
            customization.storage_backend = uploaded_image["storage_backend"]
            customization.cloudinary_public_id = uploaded_image["cloudinary_public_id"]
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        if uploaded_image:
            cleanup_admin_image_upload(
                uploaded_image["cloudinary_public_id"],
                uploaded_image["local_path"],
                f"failed homepage category image upload {category.id}",
            )
        current_app.logger.warning(
            "Homepage category card save failed for %s (%s).",
            category.id,
            type(exc).__name__,
        )
        flash("The homepage category card could not be saved.", "error")
        return redirect(url_for("admin.home_category_cards"))

    if uploaded_image:
        cleanup_admin_image_upload(
            old_cloudinary_id, old_local_path, f"replaced homepage category image {category.id}"
        )
    flash(f"Homepage card for {category.name} saved.", "success")
    return redirect(url_for("admin.home_category_cards"))


@admin_bp.post("/home-category-cards/custom")
@login_required
def create_home_category_custom_card():
    if not home_category_card_schema_ready():
        flash(
            "Homepage category-card storage is unavailable. Run "
            "`flask --app manage:app migrate-home-category-cards`, then try again.",
            "error",
        )
        return redirect(url_for("admin.home_category_cards"))

    display_name = (request.form.get("display_name") or "").strip()
    if not display_name or len(display_name) > 100:
        flash("Enter a card name of 1 to 100 characters.", "error")
        return redirect(url_for("admin.home_category_cards"))
    destination, error = _resolve_home_category_card_destination(
        request.form.get("destination")
    )
    if error:
        flash(error, "error")
        return redirect(url_for("admin.home_category_cards"))
    image_scale = _parse_home_category_card_image_scale()
    if image_scale is None:
        flash("The image size must be a whole-number percentage.", "error")
        return redirect(url_for("admin.home_category_cards"))

    image_file = request.files.get("image")
    if not image_file or not image_file.filename:
        flash("Choose an image for the new homepage card.", "error")
        return redirect(url_for("admin.home_category_cards"))
    data = image_file.read(current_app.config["MAX_CONTENT_LENGTH"] + 1)
    extension, error = validate_image_bytes(image_file.filename, data)
    if error:
        flash(error, "error")
        return redirect(url_for("admin.home_category_cards"))

    upload_key = f"custom-{uuid4().hex}"
    try:
        uploaded_image = store_admin_image_upload(
            data,
            image_file.filename,
            f"home-category-cards/{upload_key}",
            f"{upload_key}.{extension}",
        )
    except Exception as exc:
        current_app.logger.warning(
            "Custom homepage category image upload failed (%s).",
            type(exc).__name__,
        )
        flash("The category image could not be uploaded. Check the file and try again.", "error")
        return redirect(url_for("admin.home_category_cards"))

    custom_card = HomeCategoryCustomCard(
        destination_type=destination["type"],
        destination_category_id=destination["category_id"],
        destination_product_id=destination["product_id"],
        display_name=display_name,
        image_scale=image_scale,
        filename=uploaded_image["filename"],
        storage_backend=uploaded_image["storage_backend"],
        cloudinary_public_id=uploaded_image["cloudinary_public_id"],
    )
    try:
        ordered_cards = get_home_category_cards()
        cards_by_key = {card["card_key"]: card for card in ordered_cards}
        ordered_keys = [card["card_key"] for card in ordered_cards]
        db.session.add(custom_card)
        db.session.flush()
        new_card_key = f"custom:{custom_card.id}"
        cards_by_key[new_card_key] = {
            "card_key": new_card_key,
            "card_type": "custom",
            "category": None,
            "customization": custom_card,
        }
        ordered_keys.append(new_card_key)
        _persist_home_category_card_order(ordered_keys, cards_by_key)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        cleanup_admin_image_upload(
            uploaded_image["cloudinary_public_id"],
            uploaded_image["local_path"],
            f"failed custom homepage category image {upload_key}",
        )
        current_app.logger.warning(
            "Custom homepage category card save failed (%s).",
            type(exc).__name__,
        )
        flash("The custom homepage card could not be saved.", "error")
        return redirect(url_for("admin.home_category_cards"))

    flash(f'Custom homepage card "{display_name}" added.', "success")
    return redirect(url_for("admin.home_category_cards"))


@admin_bp.post("/home-category-cards/custom/<int:card_id>")
@login_required
def save_home_category_custom_card(card_id):
    if not home_category_card_schema_ready():
        flash(
            "Homepage category-card storage is unavailable. Run "
            "`flask --app manage:app migrate-home-category-cards`, then try again.",
            "error",
        )
        return redirect(url_for("admin.home_category_cards"))

    custom_card = HomeCategoryCustomCard.query.filter_by(id=card_id).first_or_404()
    display_name = (request.form.get("display_name") or "").strip()
    if not display_name or len(display_name) > 100:
        flash("Enter a card name of 1 to 100 characters.", "error")
        return redirect(url_for("admin.home_category_cards"))
    destination, error = _resolve_home_category_card_destination(
        request.form.get("destination")
    )
    if error:
        flash(error, "error")
        return redirect(url_for("admin.home_category_cards"))
    try:
        image_offset_x = _parse_home_category_card_image_offset(
            request.form.get("image_offset_x", "0")
        )
        image_offset_y = _parse_home_category_card_image_offset(
            request.form.get("image_offset_y", "0")
        )
    except (TypeError, ValueError):
        flash("The image position must use valid numeric offsets.", "error")
        return redirect(url_for("admin.home_category_cards"))
    image_offset_x = max(
        -HOME_CATEGORY_CARD_IMAGE_OFFSET_X_MAX,
        min(HOME_CATEGORY_CARD_IMAGE_OFFSET_X_MAX, image_offset_x),
    )
    image_offset_y = max(
        -HOME_CATEGORY_CARD_IMAGE_OFFSET_Y_MAX,
        min(HOME_CATEGORY_CARD_IMAGE_OFFSET_Y_MAX, image_offset_y),
    )
    image_scale = _parse_home_category_card_image_scale()
    if image_scale is None:
        flash("The image size must be a whole-number percentage.", "error")
        return redirect(url_for("admin.home_category_cards"))

    image_file = request.files.get("image")
    uploaded_image = None
    if image_file and image_file.filename:
        data = image_file.read(current_app.config["MAX_CONTENT_LENGTH"] + 1)
        extension, error = validate_image_bytes(image_file.filename, data)
        if error:
            flash(error, "error")
            return redirect(url_for("admin.home_category_cards"))
        upload_key = f"custom-{uuid4().hex}"
        try:
            uploaded_image = store_admin_image_upload(
                data,
                image_file.filename,
                f"home-category-cards/{upload_key}",
                f"{upload_key}.{extension}",
            )
        except Exception as exc:
            current_app.logger.warning(
                "Custom homepage category image upload failed (%s).",
                type(exc).__name__,
            )
            flash("The category image could not be uploaded. Check the file and try again.", "error")
            return redirect(url_for("admin.home_category_cards"))

    old_cloudinary_id = custom_card.cloudinary_public_id
    old_local_path = legacy_local_image_path(custom_card)
    try:
        custom_card.destination_type = destination["type"]
        custom_card.destination_category_id = destination["category_id"]
        custom_card.destination_product_id = destination["product_id"]
        custom_card.display_name = display_name
        custom_card.image_offset_x = image_offset_x
        custom_card.image_offset_y = image_offset_y
        custom_card.image_scale = image_scale
        if uploaded_image:
            custom_card.filename = uploaded_image["filename"]
            custom_card.storage_backend = uploaded_image["storage_backend"]
            custom_card.cloudinary_public_id = uploaded_image["cloudinary_public_id"]
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        if uploaded_image:
            cleanup_admin_image_upload(
                uploaded_image["cloudinary_public_id"],
                uploaded_image["local_path"],
                f"failed custom homepage category image {card_id}",
            )
        current_app.logger.warning(
            "Custom homepage category card save failed for %s (%s).",
            card_id,
            type(exc).__name__,
        )
        flash("The custom homepage card could not be saved.", "error")
        return redirect(url_for("admin.home_category_cards"))

    if uploaded_image:
        cleanup_admin_image_upload(
            old_cloudinary_id, old_local_path, f"replaced custom homepage category image {card_id}"
        )
    flash(f'Custom homepage card "{display_name}" saved.', "success")
    return redirect(url_for("admin.home_category_cards"))


@admin_bp.post("/home-category-cards/custom/<int:card_id>/delete")
@login_required
def delete_home_category_custom_card(card_id):
    if not home_category_card_schema_ready():
        flash(
            "Homepage category-card storage is unavailable. Run "
            "`flask --app manage:app migrate-home-category-cards`, then try again.",
            "error",
        )
        return redirect(url_for("admin.home_category_cards"))
    custom_card = HomeCategoryCustomCard.query.filter_by(id=card_id).first_or_404()
    old_cloudinary_id = custom_card.cloudinary_public_id
    old_local_path = legacy_local_image_path(custom_card)
    display_name = custom_card.display_name
    try:
        db.session.delete(custom_card)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        current_app.logger.warning(
            "Custom homepage category card delete failed for %s (%s).",
            card_id,
            type(exc).__name__,
        )
        flash("The custom homepage card could not be deleted.", "error")
        return redirect(url_for("admin.home_category_cards"))
    cleanup_admin_image_upload(
        old_cloudinary_id, old_local_path, f"deleted custom homepage category image {card_id}"
    )
    flash(f'Custom homepage card "{display_name}" deleted.', "success")
    return redirect(url_for("admin.home_category_cards"))


@admin_bp.post("/home-category-cards/reorder")
@login_required
def reorder_home_category_cards():
    if not home_category_card_schema_ready():
        return jsonify(ok=False, error="Homepage category-card storage is unavailable."), 503

    payload = request.get_json(silent=True)
    card_keys = payload.get("card_keys") if isinstance(payload, dict) else None
    if not isinstance(card_keys, list) or any(
        not isinstance(card_key, str) for card_key in card_keys
    ):
        return jsonify(ok=False, error="Provide the ordered list of homepage cards."), 400
    if len(card_keys) != len(set(card_keys)):
        return jsonify(ok=False, error="A card can only appear once."), 400

    active_category_ids = {
        category.id
        for category in Category.query.filter(
            Category.products.any(Product.active.is_(True))
        ).all()
    }
    custom_card_ids = {
        card_id
        for (card_id,) in db.session.query(HomeCategoryCustomCard.id).all()
    }
    expected_card_keys = {
        *(f"category:{category_id}" for category_id in active_category_ids),
        *(f"custom:{card_id}" for card_id in custom_card_ids),
    }
    if set(card_keys) != expected_card_keys:
        return jsonify(
            ok=False,
            error="The card list changed. Reload the page and try again.",
        ), 409

    try:
        cards_by_key = {
            card["card_key"]: card for card in get_home_category_cards()
        }
        _persist_home_category_card_order(card_keys, cards_by_key)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        current_app.logger.warning(
            "Homepage category card reorder failed (%s).",
            type(exc).__name__,
        )
        return jsonify(ok=False, error="The card order could not be saved."), 500
    return jsonify(ok=True)


@admin_bp.get("/category-thumbnails")
@login_required
def category_thumbnails():
    schema_ready = category_thumbnails_schema_ready()
    categories = Category.query.order_by(Category.name.asc()).all()
    categories_by_group = {group["key"]: [category for category in categories if category_group_key(category.name) == group["key"]] for group in CATEGORY_GROUPS}
    thumbnails = {}
    if schema_ready:
        thumbnails = {image.group_key: image for image in CategoryThumbnail.query.all()}
    cards = []
    for group in CATEGORY_GROUPS:
        category_ids = [category.id for category in categories_by_group[group["key"]]]
        fallback_product = Product.query.filter(Product.active.is_(True), Product.category_id.in_(category_ids or [-1])).order_by(Product.updated_at.desc(), Product.id.desc()).first()
        cards.append({"group": group, "thumbnail": thumbnails.get(group["key"]), "fallback_product": fallback_product})
    return render_template("admin/category_thumbnails.html", title="Category thumbnails", schema_ready=schema_ready, cards=cards)


@admin_bp.post("/category-thumbnails/<group_key>")
@login_required
def save_category_thumbnail(group_key):
    group = CATEGORY_GROUPS_BY_KEY.get(group_key)
    if not group:
        flash("Choose one of the homepage category groups.", "error")
        return redirect(url_for("admin.category_thumbnails"))
    if not category_thumbnails_schema_ready():
        flash("Category thumbnail storage is not installed. Run the category thumbnail schema migration, then try again.", "error")
        return redirect(url_for("admin.category_thumbnails"))

    thumbnail = CategoryThumbnail.query.filter_by(group_key=group_key).first()
    if request.form.get("remove_thumbnail"):
        if thumbnail:
            old_cloudinary_id = thumbnail.cloudinary_public_id
            old_local_path = legacy_local_image_path(thumbnail)
            db.session.delete(thumbnail)
            db.session.commit()
            cleanup_admin_image_upload(
                old_cloudinary_id, old_local_path, f"category thumbnail {group_key}"
            )
            flash(f"Custom thumbnail removed for {group['name']}; the homepage will use a product photo instead.", "success")
        return redirect(url_for("admin.category_thumbnails"))

    image_file = request.files.get("image")
    if not image_file or not image_file.filename:
        flash("Choose an image file for this category first.", "error")
        return redirect(url_for("admin.category_thumbnails"))
    data = image_file.read(current_app.config["MAX_CONTENT_LENGTH"] + 1)
    extension, error = validate_image_bytes(image_file.filename, data)
    if error:
        flash(error, "error")
        return redirect(url_for("admin.category_thumbnails"))

    old_cloudinary_id = thumbnail.cloudinary_public_id if thumbnail else ""
    old_local_path = legacy_local_image_path(thumbnail) if thumbnail else None
    uploaded_image = None
    try:
        uploaded_image = store_admin_image_upload(
            data,
            image_file.filename,
            f"category-thumbnails/{group_key}",
            f"{group_key}.{extension}",
        )

        if not thumbnail:
            thumbnail = CategoryThumbnail(group_key=group_key)
            db.session.add(thumbnail)
        thumbnail.filename = uploaded_image["filename"]
        thumbnail.storage_backend = uploaded_image["storage_backend"]
        thumbnail.cloudinary_public_id = uploaded_image["cloudinary_public_id"]
        thumbnail.alt_text = (request.form.get("alt_text") or "").strip()[:255] or group["name"]
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        if uploaded_image:
            cleanup_admin_image_upload(
                uploaded_image["cloudinary_public_id"],
                uploaded_image["local_path"],
                f"failed category thumbnail upload {group_key}",
            )
        current_app.logger.warning("Category thumbnail upload failed for group %s: %s", group_key, exc)
        flash("The category thumbnail could not be saved. Check the file and try again.", "error")
        return redirect(url_for("admin.category_thumbnails"))

    cleanup_admin_image_upload(
        old_cloudinary_id, old_local_path, f"replaced category thumbnail {group_key}"
    )
    flash(f"Thumbnail saved for {group['name']}.", "success")
    return redirect(url_for("admin.category_thumbnails"))

@admin_bp.route("/products/new", methods=["GET", "POST"])
@admin_bp.route("/products/<int:product_id>/edit", methods=["GET", "POST"])
@login_required
def product_form(product_id=None):
    product = Product.query.get(product_id) if product_id else None
    categories = Category.query.order_by(Category.name).all()
    details_ready = product_details_schema_ready()
    product_details = (
        ProductDetails.query.filter_by(product_id=product.id).first()
        if product and details_ready else None
    )
    variant_details = {}
    if product and details_ready:
        variant_details = {
            detail.variant_id: detail
            for detail in ProductVariantDetails.query.filter(
                ProductVariantDetails.variant_id.in_([variant.id for variant in product.variants])
            ).all()
        } if product.variants else {}
    content_sections = (
        ProductContentSection.query.filter_by(product_id=product.id)
        .order_by(ProductContentSection.sort_order, ProductContentSection.id).all()
        if product and details_ready else []
    )
    from app.services.product_image_crops import (
        PRODUCT_IMAGE_CROP_PROFILES,
        normalize_product_image_crop,
        product_image_crop_schema_ready,
        save_product_image_crop_settings,
    )
    image_crop_storage_ready = product_image_crop_schema_ready()

    def render_product_form(
        *, variant_form_rows=None, content_section_rows=None, details_form=None,
        display_note="", inventory_mode=None
    ):
        description_source = (
            details_form.get("detailed_description_html", "")
            if details_form else
            product_details.detailed_description_html if product_details else ""
        )
        return render_template(
            "admin/product_form.html",
            title="Product",
            product=product,
            categories=categories,
            variant_form_rows=(
                variant_form_rows if variant_form_rows is not None
                else product_variant_form_rows(product, variant_details)
            ),
            inventory_mode=inventory_mode or ("variants" if product and product.variants else "simple"),
            form_display_note=display_note,
            details_ready=details_ready,
            product_details=product_details,
            content_section_rows=(
                content_section_rows if content_section_rows is not None
                else product_content_section_form_rows(content_sections)
            ),
            details_form=details_form,
            rich_description_preview=sanitize_product_html(description_source) if details_ready else "",
            image_crop_storage_ready=image_crop_storage_ready,
            image_crop_profiles=PRODUCT_IMAGE_CROP_PROFILES,
        )

    from app.services.product_display_notes import get_product_display_note
    form_display_note = get_product_display_note(product.id) if product else ""
    if request.method == "POST":
        form_display_note = request.form.get("display_note", "").strip()[:180]
        details_form = request.form
        variant_form_rows = (
            submitted_variant_form_rows(request.form)
            if "variant_size" in request.form else None
        )
        has_submitted_variant_values = any(
            any(str(row.get(field, "")).strip() for field in (
                "size", "color", "style", "material", "pack_size", "sku",
                "price", "previous_price", "unit_cost", "stock_quantity",
                "image_id", "image_url", "description_override_html",
            ))
            for row in (variant_form_rows or [])
        )
        inventory_mode = request.form.get("inventory_mode", "").strip().lower()
        if not inventory_mode:
            inventory_mode = (
                "variants"
                if (product and product.variants)
                or has_submitted_variant_values
                or request.form.get("variants_text", "").strip()
                else "simple"
            )
        if inventory_mode not in {"simple", "variants"}:
            flash("Choose either a single item or tracked variations.", "error")
            return render_product_form(
                variant_form_rows=variant_form_rows,
                details_form=details_form,
                display_note=form_display_note,
                inventory_mode="variants" if product and product.variants else "simple",
            )
        if inventory_mode == "simple" and product and product.variants:
            flash(
                "This product already has variations. Keep it in variation mode so existing option inventory is preserved.",
                "error",
            )
            return render_product_form(
                details_form=details_form,
                display_note=form_display_note,
                inventory_mode="variants",
            )
        content_section_rows = (
            submitted_product_content_section_rows(request.form)
            if "content_section_title" in request.form else None
        )
        content_section_image_files = [
            request.files.get(f"content_section_image_file_{index}")
            for index in range(len(content_section_rows or []))
        ]
        uploaded_content_image_rows = {
            index for index, image_file in enumerate(content_section_image_files)
            if image_file and image_file.filename
        }
        detail_field_names = (
            "brand", "model", "introduction", "detailed_description_html", "key_features",
            "specifications", "box_contents", "manufacturer", "warranty_period",
            "warranty_type", "care_instructions", "additional_information", "delivery_note",
            "returns_note", "seo_title", "seo_description",
        )
        if not details_ready and (
            any(request.form.get(name, "").strip() for name in detail_field_names)
            or any(value.strip() for value in request.form.getlist("variant_description_override_html"))
            or any(
                value.strip()
                for field in ("title", "body_text", "image_id", "image_alt", "image_caption")
                for value in request.form.getlist(f"content_section_{field}")
            )
            or uploaded_content_image_rows
        ):
            flash(
                "Product details storage is not installed. Run "
                "'flask --app manage:app migrate-product-details-schema' before saving these fields.",
                "error",
            )
            return render_product_form(
                variant_form_rows=variant_form_rows,
                content_section_rows=content_section_rows,
                details_form=details_form,
                display_note=form_display_note,
                inventory_mode=inventory_mode,
            )
        crop_updates = []
        if product:
            try:
                for image in product.images:
                    for profile, _ in PRODUCT_IMAGE_CROP_PROFILES:
                        field_name = f"image_crop_{profile}_{image.id}"
                        if field_name in request.form:
                            if not image_crop_storage_ready:
                                raise RuntimeError("Product image crop storage is not ready.")
                            crop_updates.append((
                                image.id,
                                profile,
                                normalize_product_image_crop(request.form[field_name]),
                            ))
            except (RuntimeError, ValueError) as exc:
                flash(str(exc), "error")
                return render_product_form(
                    variant_form_rows=variant_form_rows,
                    content_section_rows=content_section_rows,
                    details_form=details_form,
                    display_note=form_display_note,
                    inventory_mode=inventory_mode,
                )
        if not product:
            product = Product(category_id=categories[0].id if categories else None)
        product.name = request.form["name"].strip()
        product.slug = unique_slug(product.name, product.id)
        product.sku = request.form.get("sku", "").strip()[:80]
        product.category_id = int(request.form["category_id"])
        product.description = request.form.get("description", "").strip()
        product.active = bool(request.form.get("active"))
        product.featured = bool(request.form.get("featured"))
        if inventory_mode == "simple":
            product.price_cents = parse_money(
                request.form.get("simple_price", request.form.get("price"))
            )
            product.previous_price_cents = parse_money(
                request.form.get("simple_previous_price", request.form.get("previous_price"))
            )
            product.stock_quantity = max(
                0,
                int(request.form.get("simple_stock_quantity", request.form.get("stock_quantity")) or 0),
            )
            product.low_stock_threshold = max(
                0,
                int(request.form.get(
                    "simple_low_stock_threshold",
                    request.form.get("low_stock_threshold", product.low_stock_threshold or 3),
                ) or 0),
            )
            product.unit_cost_cents = parse_money(
                request.form.get("simple_unit_cost", request.form.get("unit_cost"))
            )
            product.size_options = request.form.get(
                "simple_size_options", request.form.get("size_options", "")
            ).strip()[:255]
            product.color_options = request.form.get(
                "simple_color_options", request.form.get("color_options", "")
            ).strip()[:255]
        else:
            if "price" in request.form:
                product.price_cents = parse_money(request.form.get("price"))
                product.previous_price_cents = parse_money(request.form.get("previous_price"))
                product.stock_quantity = max(0, int(request.form.get("stock_quantity") or 0))
                product.low_stock_threshold = max(
                    0, int(request.form.get("low_stock_threshold") or product.low_stock_threshold or 0)
                )
                product.unit_cost_cents = parse_money(request.form.get("unit_cost"))
            product.size_options = ""
            product.color_options = ""

        legacy_variant_files = request.files.getlist("variant_image_files")

        def variant_image_file_for(index):
            if index < 0:
                return None
            named_file = request.files.get(f"variant_image_file_{index}")
            if named_file and named_file.filename:
                return named_file
            if index < len(legacy_variant_files) and legacy_variant_files[index].filename:
                return legacy_variant_files[index]
            return None

        try:
            detail_values = parse_product_details_form(request.form) if details_ready else None
            content_section_values = (
                parse_product_content_sections(
                    request.form, product, uploaded_content_image_rows
                )
                if details_ready and content_section_rows is not None else None
            )
            if inventory_mode == "simple":
                variant_rows = []
                synced_variants = sync_product_variants(product, variant_rows)
            else:
                variant_rows = (
                    parse_variant_form_rows(request.form, product)
                    if variant_form_rows is not None
                    else parse_variant_rows(request.form.get("variants_text", ""), product)
                )
                if not variant_rows:
                    raise ValueError("Add at least one purchasable variation, or keep this as a single item.")
                for row in variant_rows:
                    image_file = variant_image_file_for(row.get("_form_index", -1))
                    if image_file and (row.get("image_id") or row.get("image_url")):
                        raise ValueError("Choose a gallery image, upload an image, or paste a Cloudinary URL for each variant—not more than one.")
                    if image_file:
                        row["image_source_present"] = True
                    if row.get("image_url"):
                        image_url = row["image_url"]
                        parsed_image_url = urlparse(image_url)
                        if (
                            parsed_image_url.scheme != "https"
                            or parsed_image_url.hostname != "res.cloudinary.com"
                            or "/image/upload/" not in parsed_image_url.path
                        ):
                            raise ValueError("Paste a secure Cloudinary delivery URL for the variant image.")
                    if row.get("price_cents") is None:
                        row["price_cents"] = product.price_cents
                    if row.get("active") and row.get("price_cents") is None:
                        raise ValueError("Enter a selling price for every available variation.")
                synced_variants = sync_product_variants(product, variant_rows)
                active_variants = [variant for variant in synced_variants if variant.active]
                price_variants = [
                    variant for variant in (active_variants or synced_variants)
                    if variant.effective_price_cents is not None
                ]
                if price_variants:
                    lowest_price_variant = min(
                        price_variants, key=lambda variant: variant.effective_price_cents
                    )
                    product.price_cents = lowest_price_variant.effective_price_cents
                    product.previous_price_cents = (
                        lowest_price_variant.previous_price_cents
                        if lowest_price_variant.has_discount else None
                    )
                elif active_variants:
                    raise ValueError("Enter a selling price for every available variation.")
                product.stock_quantity = sum(variant.stock_quantity for variant in active_variants)
                product.low_stock_threshold = sum(
                    variant.low_stock_threshold for variant in active_variants
                )
                unit_costs = [
                    variant.unit_cost_cents for variant in active_variants
                    if variant.unit_cost_cents is not None
                ]
                product.unit_cost_cents = min(unit_costs) if unit_costs else None
        except ValueError as exc:
            flash(str(exc), "error")
            return render_product_form(
                variant_form_rows=variant_form_rows,
                content_section_rows=content_section_rows,
                details_form=details_form,
                display_note=form_display_note,
                inventory_mode=inventory_mode,
            )
        db.session.add(product)
        db.session.flush()
        if not product.sku:
            product.sku = product_sku(product.id)
        for variant in synced_variants:
            if not variant.sku:
                variant.sku = variant_sku(product.id, variant.id)
        save_images(request.files.getlist("images"), product)
        if content_section_values is not None:
            saved_content_sections = []
            for section in content_section_values:
                upload_index = section.pop("image_upload_index", None)
                if upload_index is not None:
                    image_file = (
                        content_section_image_files[upload_index]
                        if upload_index < len(content_section_image_files) else None
                    )
                    image = save_product_story_image(image_file, product, section["image_alt"])
                    if image:
                        section["image_id"] = image.id
                    else:
                        section["image_id"] = None
                        section["image_alt"] = ""
                        section["image_caption"] = ""
                        if not section["body_text"]:
                            continue
                saved_content_sections.append(section)
            content_section_values = saved_content_sections
        if inventory_mode == "variants":
            for row, variant in zip(variant_rows, synced_variants):
                image_file = variant_image_file_for(row.get("_form_index", -1))
                image = (
                    save_variant_image(image_file, product)
                    if image_file else
                    save_image_from_url(row.get("image_url"), product)
                    if row.get("image_url") else
                    None
                )
                if (image_file or row.get("image_url")) and image is None:
                    db.session.rollback()
                    return render_product_form(
                        variant_form_rows=variant_form_rows,
                        content_section_rows=content_section_rows,
                        details_form=details_form,
                        display_note=form_display_note,
                        inventory_mode=inventory_mode,
                    )
                if image:
                    db.session.flush()
                    variant.image_id = image.id
        if details_ready:
            if product_details is None and any(detail_values.values()):
                product_details = ProductDetails(product=product)
                db.session.add(product_details)
            if product_details:
                for key, value in detail_values.items():
                    setattr(product_details, key, value)
            if inventory_mode == "variants":
                for row, variant in zip(variant_rows, synced_variants):
                    description = row.get("description_override_html", "")
                    existing = variant_details.get(variant.id)
                    if description:
                        if existing is None:
                            existing = ProductVariantDetails(variant=variant)
                            db.session.add(existing)
                        existing.description_override_html = description
                    elif existing is not None:
                        db.session.delete(existing)
            if content_section_values is not None:
                ProductContentSection.query.filter_by(product_id=product.id).delete(
                    synchronize_session=False
                )
                db.session.add_all(
                    ProductContentSection(product_id=product.id, **section)
                    for section in content_section_values
                )
        for image_url in request.form.getlist("online_image_url"):
            save_image_from_url(image_url, product)
        if not product.images:
            db.session.rollback()
            flash("Add at least one main product image before saving.", "error")
            return render_product_form(
                variant_form_rows=variant_form_rows,
                content_section_rows=content_section_rows,
                details_form=details_form,
                display_note=form_display_note,
                inventory_mode=inventory_mode,
            )
        try:
            for image_id, profile, settings in crop_updates:
                save_product_image_crop_settings(image_id, profile, settings)
        except (RuntimeError, SQLAlchemyError) as exc:
            db.session.rollback()
            current_app.logger.error(
                "Could not save product image crop settings product_id=%s error_type=%s",
                product.id,
                type(exc).__name__,
            )
            flash("Product changes were not saved because the image crop settings could not be saved.", "error")
            return render_product_form(
                variant_form_rows=variant_form_rows,
                content_section_rows=content_section_rows,
                details_form=details_form,
                display_note=form_display_note,
                inventory_mode=inventory_mode,
            )
        if product.images and not any(image.is_primary for image in product.images):
            product.images[0].is_primary = True
        db.session.commit()
        from app.services.product_display_notes import product_display_note_schema_ready, save_product_display_note
        if product_display_note_schema_ready():
            try:
                save_product_display_note(product.id, form_display_note)
                db.session.commit()
                flash("Product saved. Display note saved.", "success")
            except Exception as exc:
                db.session.rollback()
                current_app.logger.warning("Could not save a product display note (%s).", type(exc).__name__)
                flash("Product saved, but its short display note could not be saved. Please try again later.", "warning")
        else:
            flash("Product saved. Short display notes are temporarily unavailable and will be saved after setup completes.", "warning")
        return redirect(url_for("admin.products"))
    return render_product_form(display_note=form_display_note)


@admin_bp.route("/product-code-guide", methods=["GET", "POST"])
@login_required
def product_code_guide():
    products = Product.query.order_by(Product.id).all()
    product_ids = [product.id for product in products]
    variants = (
        ProductVariant.query.filter(ProductVariant.product_id.in_(product_ids))
        .order_by(ProductVariant.product_id, ProductVariant.sort_order, ProductVariant.id)
        .all()
        if product_ids else []
    )
    variants_by_product = {}
    for variant in variants:
        variants_by_product.setdefault(variant.product_id, []).append(variant)
    variant_count = len(variants)
    if request.method == "POST":
        if request.form.get("confirm", "").strip() != "REGENERATE":
            flash("Type REGENERATE to confirm changing every product and variation code.", "error")
            return render_template(
                "admin/product_sku_guide.html",
                title="Product code guide",
                products=products,
                variants_by_product=variants_by_product,
                variant_count=variant_count,
            )
        for product in products:
            product.sku = product_sku(product.id)
        for variant in variants:
            variant.sku = variant_sku(variant.product_id, variant.id)
        db.session.commit()
        flash(
            f"Regenerated codes for {len(products)} products and {variant_count} variations.",
            "success",
        )
        return redirect(url_for("admin.product_code_guide"))
    return render_template(
        "admin/product_sku_guide.html",
        title="Product code guide",
        products=products,
        variants_by_product=variants_by_product,
        variant_count=variant_count,
    )

@admin_bp.post("/products/<int:product_id>/stock")
@login_required
def stock_adjust(product_id):
    product = Product.query.get_or_404(product_id)
    variant_id = request.form.get("variant_id")
    try:
        change = int(request.form.get("change") or 0)
        if variant_id:
            variant = ProductVariant.query.filter_by(id=int(variant_id), product_id=product.id).first_or_404()
            adjust_variant_stock(variant, change, request.form.get("reason", "Manual variant adjustment"), current_user)
        else:
            adjust_stock(product, change, request.form.get("reason", "Manual adjustment"), current_user)
        db.session.commit()
        if change > 0:
            try:
                from app.services.inventory import dispatch_queued_restock_alerts
                dispatch_queued_restock_alerts(product)
            except Exception as exc:
                db.session.rollback()
                current_app.logger.error(
                    "restock_notification_dispatch_failed product_id=%s error_type=%s",
                    product.id, type(exc).__name__,
                )
        flash("Stock updated.", "success")
    except (ValueError, InventoryError) as exc:
        db.session.rollback()
        flash(str(exc), "error")
    return redirect(url_for("admin.products"))

@admin_bp.post("/products/<int:product_id>/sold-out")
@login_required
def mark_sold_out(product_id):
    product = Product.query.get_or_404(product_id)
    product.stock_quantity = 0
    for variant in product.variants:
        variant.stock_quantity = 0
        variant.active = False
    product.active = False
    db.session.add(InventoryMovement(product=product, change=0, quantity_after=0, reason="Marked sold out"))
    db.session.commit()
    flash("Product marked sold out and hidden.", "success")
    return redirect(url_for("admin.products"))

@admin_bp.post("/products/<int:product_id>/delete")
@login_required
def delete_product(product_id):
    product = Product.query.get_or_404(product_id)
    if request.form.get("confirm") != "DELETE":
        flash("Type DELETE to confirm product deletion.", "error")
        return redirect(url_for("admin.product_form", product_id=product.id))
    try:
        for image in product.images:
            remove_product_image_asset(image)
    except ImageStorageError as exc:
        db.session.rollback()
        flash(str(exc), "error")
        return redirect(url_for("admin.product_form", product_id=product.id))
    if mamba_collection_schema_ready():
        mamba_item = MambaCollectionItem.query.filter_by(product_id=product.id).first()
        if mamba_item:
            db.session.delete(mamba_item)
    db.session.delete(product)
    db.session.commit()
    flash("Product deleted.", "success")
    return redirect(url_for("admin.products"))

@admin_bp.post("/products/<int:product_id>/images/<int:image_id>/primary")
@login_required
def set_primary_image(product_id, image_id):
    product = Product.query.get_or_404(product_id)
    image = ProductImage.query.filter_by(id=image_id, product_id=product.id).first_or_404()
    for item in product.images:
        item.is_primary = item.id == image.id
    db.session.commit()
    flash("Primary image updated.", "success")
    return redirect(url_for("admin.product_form", product_id=product.id))


@admin_bp.post("/products/<int:product_id>/images/<int:image_id>/move")
@login_required
def move_product_image(product_id, image_id):
    product = Product.query.get_or_404(product_id)
    image = ProductImage.query.filter_by(id=image_id, product_id=product.id).first_or_404()
    direction = request.form.get("direction")
    if direction not in {"up", "down"}:
        flash("Choose a valid image order direction.", "error")
        return redirect(url_for("admin.product_form", product_id=product.id))
    images = sorted(product.images, key=lambda item: (item.sort_order, item.id))
    current_index = images.index(image)
    target_index = current_index - 1 if direction == "up" else current_index + 1
    if 0 <= target_index < len(images):
        images[current_index], images[target_index] = images[target_index], images[current_index]
        for order, item in enumerate(images):
            item.sort_order = order
        db.session.commit()
        flash("Product image order updated.", "success")
    return redirect(url_for("admin.product_form", product_id=product.id))


@admin_bp.post("/products/<int:product_id>/images/<int:image_id>/delete")
@login_required
def delete_product_image(product_id, image_id):
    product = Product.query.get_or_404(product_id)
    image = ProductImage.query.filter_by(id=image_id, product_id=product.id).first_or_404()
    was_primary = image.is_primary
    try:
        remove_product_image_asset(image)
    except ImageStorageError as exc:
        db.session.rollback()
        flash(str(exc), "error")
        return redirect(url_for("admin.product_form", product_id=product.id))
    for variant in product.variants:
        if variant.image_id == image.id:
            variant.image_id = None
    db.session.delete(image)
    db.session.flush()
    if was_primary and product.images:
        product.images[0].is_primary = True
    db.session.commit()
    flash("Image removed.", "success")
    return redirect(url_for("admin.product_form", product_id=product.id))

@admin_bp.route("/inventory")
@login_required
def inventory():
    movements = InventoryMovement.query.order_by(InventoryMovement.created_at.desc()).limit(100).all()
    return render_template("admin/inventory.html", title="Inventory", products=Product.query.order_by(Product.stock_quantity).all(), movements=movements)

@admin_bp.route("/orders")
@login_required
def orders():
    q = request.args.get("q", "").strip()
    payment_status = request.args.get("payment_status", "").strip()
    status = request.args.get("status", "").strip()
    query = Order.query
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Order.reference.ilike(like), Order.customer_name.ilike(like), Order.customer_phone.ilike(like)))
    if payment_status:
        query = query.filter(Order.payment_status == payment_status)
    if status:
        query = query.filter(Order.status == status)
    orders = (
        query.order_by(Order.created_at.desc())
        .options(selectinload(Order.history), selectinload(Order.payment_attempts))
        .all()
    )
    status_options = {order.id: allowed_order_statuses(order) for order in orders}
    order_progress = {order.id: order_progress_steps(order) for order in orders}
    return render_template("admin/orders.html", title="Orders", orders=orders, fulfilment_statuses=FULFILMENT_STATUSES, status_options=status_options, order_progress=order_progress, payment_statuses=PAYMENT_STATUSES, q=q, status=status, payment_status=payment_status)

@admin_bp.post("/orders/<int:order_id>/location")
@login_required
def update_order_location(order_id):
    order = Order.query.get_or_404(order_id)
    if order.fulfilment_method == "Collection":
        return jsonify({"ok": False, "error": "Location sharing is only available for delivery orders."}), 400
    if order.status in {"Completed", "Cancelled"}:
        return jsonify({"ok": False, "error": "Location sharing has ended for this order."}), 400

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "A valid current location is required."}), 400
    raw_latitude = payload.get("latitude")
    raw_longitude = payload.get("longitude")
    if (
        isinstance(raw_latitude, bool)
        or isinstance(raw_longitude, bool)
        or not isinstance(raw_latitude, (int, float))
        or not isinstance(raw_longitude, (int, float))
    ):
        return jsonify({"ok": False, "error": "A valid current location is required."}), 400

    latitude = float(raw_latitude)
    longitude = float(raw_longitude)
    if (
        not math.isfinite(latitude)
        or not math.isfinite(longitude)
        or not (-90 <= latitude <= 90 and -180 <= longitude <= 180)
    ):
        return jsonify({"ok": False, "error": "The current location is outside the valid range."}), 400

    location_update = OrderLocationUpdate(
        order=order,
        admin=current_user,
        label="FityStores delivery team",
        latitude=latitude,
        longitude=longitude,
    )
    try:
        db.session.add(location_update)
        db.session.flush()
        from app.services.customer_notifications import notify_order_location_update
        notify_order_location_update(order, location_update)
        db.session.commit()
    except SQLAlchemyError as exc:
        db.session.rollback()
        current_app.logger.error("order_location_update_database_failure order_id=%s error_type=%s", order_id, type(exc).__name__)
        return jsonify({"ok": False, "error": "The current location could not be saved. Try again shortly."}), 500

    response = jsonify({
        "ok": True,
        "location": {
            "id": location_update.id,
            "latitude": location_update.latitude,
            "longitude": location_update.longitude,
            "label": location_update.label,
            "time": location_update.created_at.strftime("%d %b %Y, %H:%M"),
        },
    })
    response.headers["Cache-Control"] = "no-store"
    return response


@admin_bp.post("/orders/<int:order_id>")
@login_required
def update_order(order_id):
    order = Order.query.get_or_404(order_id)
    try:
        if any((request.form.get(name) or "").strip() for name in (
            "tracking_location_label",
            "tracking_location_latitude",
            "tracking_location_longitude",
        )):
            raise ValueError("Manual map coordinates are no longer accepted. Use the current-location sharing control.")
        changes = update_order_status(order, request.form.get("status", order.status), request.form.get("payment_status", order.payment_status), request.form.get("notes", order.notes), current_user)
        db.session.commit()
        status_email_outcome = None
        if any(field == "status" for field, _old, _new in changes):
            event = OrderStatusHistory.query.filter_by(order_id=order.id, field="status").order_by(OrderStatusHistory.id.desc()).first()
            link = CustomerOrderLink.query.filter_by(order_id=order.id).first()
            account = link.account if link else None
            status_email_eligible = bool(account and account.active and account.email_verified_at)
            try:
                from app.services.customer_mail import notify_order_event, order_status_event_kind
                status_kind = order_status_event_kind(order.status)
                message = notify_order_event(order, status_kind, f"{status_kind}:{event.id}" if event else f"{status_kind}:{order.id}:{order.status}")
                if status_email_eligible:
                    status_email_outcome = getattr(message, "status", None) if message else "failed"
                    if status_email_outcome not in {"queued", "sending", "sent", "delivered"}:
                        status_email_outcome = "failed"
            except Exception as exc:
                db.session.rollback()
                current_app.logger.error("order_status_notification_queue_failed order_id=%s error_type=%s", order.id, type(exc).__name__)
                if status_email_eligible:
                    status_email_outcome = "failed"
            if order.status == "Completed":
                try:
                    from app.services.customer_mail import notify_order_event
                    notify_order_event(order, "review_request", f"order-review-request:{order.id}")
                except Exception:
                    current_app.logger.error("Order review request could not be prepared for order %s", order.id)
        paid_payment_change = any(
            field == "payment_status" and new_value == "Paid"
            for field, _old_value, new_value in changes
        )
        if paid_payment_change:
            event = OrderStatusHistory.query.filter_by(
                order_id=order.id,
                field="payment_status",
                new_value="Paid",
            ).order_by(OrderStatusHistory.id.desc()).first()
            try:
                from app.services.customer_mail import notify_order_event
                notify_order_event(
                    order,
                    "payment_confirmed",
                    f"payment-confirmed:{event.id}" if event else f"payment-confirmed:{order.id}",
                )
            except Exception as exc:
                current_app.logger.error("payment_confirmation_notification_queue_failed order_id=%s error_type=%s", order.id, type(exc).__name__)
        failed_payment_change = any(
            field == "payment_status" and new_value == "Failed"
            for field, _old_value, new_value in changes
        )
        if failed_payment_change:
            event = OrderStatusHistory.query.filter_by(order_id=order.id, field="payment_status").order_by(OrderStatusHistory.id.desc()).first()
            try:
                from app.services.customer_mail import notify_order_event
                notify_order_event(order, "payment_failed", f"payment-failed:{event.id}" if event else f"payment-failed:{order.id}")
            except Exception as exc:
                current_app.logger.error("payment_failure_notification_queue_failed order_id=%s error_type=%s", order.id, type(exc).__name__)
        flash("Order updated." if changes else "No status change was needed.", "success")
        if status_email_outcome == "queued":
            flash("Customer status email is awaiting provider delivery or recovery.", "info")
        elif status_email_outcome == "sending":
            flash("Customer status email is already being processed.", "info")
        elif status_email_outcome == "sent":
            flash("Customer status email was accepted by the provider; inbox delivery is not confirmed.", "info")
        elif status_email_outcome == "delivered":
            flash("Customer status email delivery was confirmed by the provider.", "info")
        elif status_email_outcome == "failed":
            flash("Order updated, but the customer status email failed; review its delivery record.", "warning")
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "error")
    except SQLAlchemyError as exc:
        db.session.rollback()
        current_app.logger.error("order_update_database_failure order_id=%s error_type=%s", order_id, type(exc).__name__)
        flash("The order update could not be confirmed. Refresh the page before retrying.", "error")
    return redirect(url_for("admin.orders"))
@admin_bp.route("/suggestions")
@login_required
def suggestions():
    return render_template("admin/suggestions.html", title="Product suggestions", suggestions=ProductSuggestion.query.order_by(ProductSuggestion.created_at.desc()).all())


@admin_bp.post("/suggestions/<int:suggestion_id>")
@login_required
def update_suggestion(suggestion_id):
    suggestion = ProductSuggestion.query.get_or_404(suggestion_id)
    suggestion.status = request.form.get("status", "pending") if request.form.get("status") in {"pending", "reviewed"} else "pending"
    db.session.commit()
    flash("Suggestion updated.", "success")
    return redirect(url_for("admin.suggestions"))


@admin_bp.route("/reviews")
@login_required
def review_admin():
    return render_template("admin/reviews.html", title="Review moderation", reviews=Review.query.order_by(Review.created_at.desc()).all())

@admin_bp.post("/reviews/<int:review_id>")
@login_required
def update_review(review_id):
    review = Review.query.get_or_404(review_id)
    status = request.form.get("status", "pending")
    if status not in {"pending", "approved", "rejected"}:
        flash("Choose a valid review status.", "error")
        return redirect(url_for("admin.review_admin"))
    review.status = status
    db.session.commit()
    flash("Review updated.", "success")
    return redirect(url_for("admin.review_admin"))

def parse_nonnegative_int_field(name, default=0):
    value = (request.form.get(name) or "").strip()
    if not value:
        return default
    try:
        return max(0, int(value))
    except ValueError as exc:
        raise ValueError(f"Enter a whole number for {name.replace('_', ' ')}.") from exc


def parse_nonnegative_money_field(name, default=0):
    value = (request.form.get(name) or "").strip()
    if not value:
        return default
    try:
        parsed = parse_money(value)
    except ValueError as exc:
        raise ValueError(f"Enter a valid amount for {name.replace('_', ' ')}.") from exc
    if parsed is None:
        return default
    return max(0, parsed)


@admin_bp.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    settings = ShopSettings.query.first() or ShopSettings()
    if not settings.id:
        db.session.add(settings)
    if request.method == "POST":
        try:
            for field in ["shop_name", "tagline", "whatsapp_number", "payment_number", "contact_email", "public_location", "collection_instructions", "delivery_area", "payment_instructions", "currency"]:
                setattr(settings, field, request.form.get(field, "").strip())
            settings.delivery_fee_cents = parse_nonnegative_money_field("delivery_fee", None)
            settings.default_low_stock_threshold = parse_nonnegative_int_field("default_low_stock_threshold", 3)
            settings.loyalty_enabled = bool(request.form.get("loyalty_enabled"))
            settings.loyalty_points_per_100 = parse_nonnegative_int_field("loyalty_points_per_100", 0)
            settings.loyalty_min_redeem_points = parse_nonnegative_int_field("loyalty_min_redeem_points", 0)
            settings.loyalty_point_value_cents = parse_nonnegative_money_field("loyalty_point_value", 0)
            settings.referral_enabled = bool(request.form.get("referral_enabled"))
            settings.referral_reward_points = parse_nonnegative_int_field("referral_reward_points", 0)
            settings.referral_min_order_cents = parse_nonnegative_money_field("referral_min_order", 0)
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "error")
            return render_template("admin/settings.html", title="Settings", settings=settings), 400
        db.session.commit()
        flash("Settings saved.", "success")
        return redirect(url_for("admin.settings"))
    return render_template("admin/settings.html", title="Settings", settings=settings)


@admin_bp.route("/cloudinary-images", methods=["GET", "POST"])
@login_required
def cloudinary_images():
    from app import backfill_cloudinary_image_ids, ensure_cloudinary_image_columns, product_image_inventory_rows

    rows = []
    if request.method == "POST":
        action = request.form.get("action")
        if action == "schema":
            try:
                ensure_cloudinary_image_columns()
                flash("Cloudinary image columns are ready.", "success")
            except Exception as exc:
                db.session.rollback()
                current_app.logger.exception("Cloudinary schema setup failed")
                flash(f"Cloudinary schema setup failed: {exc}", "error")
            return redirect(url_for("admin.cloudinary_images"))

        if action == "single":
            try:
                image = ProductImage.query.get_or_404(int(request.form.get("image_id") or 0))
                image.cloudinary_public_id = cloudinary_public_id_from_input(request.form.get("cloudinary_value"))
                image.storage_backend = "cloudinary"
                db.session.commit()
                flash(f"Cloudinary image saved for {image.product.name}.", "success")
            except ValueError as exc:
                db.session.rollback()
                flash(str(exc), "error")
            except Exception as exc:
                db.session.rollback()
                current_app.logger.exception("Cloudinary image save failed")
                flash(f"Cloudinary image save failed: {exc}", "error")
            return redirect(url_for("admin.cloudinary_images"))

        if action == "mapping":
            file = request.files.get("mapping")
            if not file or not file.filename:
                flash("Choose a CSV mapping file first.", "error")
                return redirect(url_for("admin.cloudinary_images"))
            data = file.read(current_app.config["MAX_CONTENT_LENGTH"] + 1)
            if len(data) > current_app.config["MAX_CONTENT_LENGTH"]:
                flash("Mapping file is too large.", "error")
                return redirect(url_for("admin.cloudinary_images"))
            try:
                text = data.decode("utf-8-sig")
                mapping_rows = list(csv.DictReader(io.StringIO(text)))
                apply_changes = request.form.get("apply") == "1"
                ignore_filename = request.form.get("ignore_filename") == "1"
                migrated, skipped, missing, failed = backfill_cloudinary_image_ids(mapping_rows, apply=apply_changes, ignore_filename=ignore_filename)
                mode = "applied" if apply_changes else "dry run"
                category = "success" if failed == 0 else "warning"
                flash(f"Cloudinary mapping {mode}: migrated={migrated} skipped={skipped} missing={missing} failed={failed}.", category)
            except Exception as exc:
                db.session.rollback()
                current_app.logger.exception("Cloudinary image mapping failed")
                flash(f"Cloudinary image mapping failed: {exc}", "error")
            return redirect(url_for("admin.cloudinary_images"))

    try:
        rows = product_image_inventory_rows()
    except Exception:
        rows = []
    missing_cloudinary = sum(1 for row in rows if not row["cloudinary_public_id"])
    cloudinary_ready = sum(1 for row in rows if row["cloudinary_public_id"])
    return render_template("admin/cloudinary_images.html", title="Cloudinary images", rows=rows, missing_cloudinary=missing_cloudinary, cloudinary_ready=cloudinary_ready)


@admin_bp.route("/cloudinary-images/export.csv")
@login_required
def cloudinary_images_export():
    from app import product_image_inventory_rows

    rows = product_image_inventory_rows()
    fieldnames = ["product_id", "product_slug", "product_sku", "product_name", "image_id", "filename", "sort_order", "is_primary", "storage_backend", "cloudinary_public_id"]
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(rows)
    return Response(output.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=fity-product-image-map.csv"})

@admin_bp.route("/payment-proof/<path:filename>")
@login_required
def payment_proof(filename):
    return send_from_directory(current_app.config["PAYMENT_PROOF_FOLDER"], filename, as_attachment=False)
@admin_bp.route("/enquiries")
@login_required
def enquiries():
    status = request.args.get("status", "").strip()
    query = ProductEnquiry.query
    if status:
        query = query.filter_by(status=status)
    return render_template("admin/enquiries.html", title="Product enquiries", enquiries=query.order_by(ProductEnquiry.created_at.desc()).all(), alerts=RestockAlert.query.order_by(RestockAlert.created_at.desc()).all(), status=status)


@admin_bp.post("/enquiries/<int:enquiry_id>")
@login_required
def update_enquiry(enquiry_id):
    enquiry = ProductEnquiry.query.get_or_404(enquiry_id)
    if request.form.get("status") in {"pending", "in_progress", "resolved"}:
        enquiry.status = request.form.get("status")
    enquiry.internal_response = request.form.get("internal_response", "").strip()[:1000]
    db.session.add(FinancialAuditEvent(admin=current_user, event_type="enquiry_update", entity_type="ProductEnquiry", entity_id=enquiry.id, note=enquiry.status))
    db.session.commit()
    flash("Enquiry updated.", "success")
    return redirect(url_for("admin.enquiries"))


@admin_bp.post("/restock-alerts/<int:alert_id>")
@login_required
def update_restock_alert(alert_id):
    alert = RestockAlert.query.get_or_404(alert_id)
    if request.form.get("status") in {"pending", "queued", "notified", "cancelled"}:
        alert.status = request.form.get("status")
        if alert.status == "notified":
            alert.notified_at = datetime.utcnow()
    db.session.commit()
    flash("Restock alert updated.", "success")
    return redirect(url_for("admin.enquiries"))


def report_window():
    period = request.args.get("period", "30d")
    now = datetime.utcnow()
    if period == "7d":
        return period, now - timedelta(days=7), now
    if period == "month":
        return period, now.replace(day=1, hour=0, minute=0, second=0, microsecond=0), now
    if period == "all":
        return period, None, now
    return "30d", now - timedelta(days=30), now


@admin_bp.route("/finance", methods=["GET", "POST"])
@login_required
def finance():
    if request.method == "POST":
        try:
            incurred_on = datetime.strptime(request.form.get("incurred_on", ""), "%Y-%m-%d").date()
            amount = parse_money(request.form.get("amount"))
            if amount is None:
                raise ValueError("Enter an expense amount.")
            expense = Expense(amount_cents=amount, category=request.form.get("category", "Other operating costs")[:60], incurred_on=incurred_on, description=request.form.get("description", "").strip()[:255], reference=request.form.get("reference", "").strip()[:120], admin=current_user)
            db.session.add(expense)
            db.session.add(FinancialAuditEvent(admin=current_user, event_type="expense_created", entity_type="Expense", note=expense.description))
            db.session.commit()
            flash("Expense recorded.", "success")
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "error")
        return redirect(url_for("admin.finance"))
    period, start, end = report_window()
    summary = sales_summary(start, end)
    expenses = Expense.query.filter_by(voided=False).order_by(Expense.incurred_on.desc(), Expense.created_at.desc()).limit(50).all()
    return render_template("admin/finance.html", title="Finance", summary=summary, expenses=expenses, period=period)


@admin_bp.post("/expenses/<int:expense_id>/void")
@login_required
def void_expense(expense_id):
    expense = Expense.query.get_or_404(expense_id)
    expense.voided = True
    expense.correction_note = request.form.get("correction_note", "Voided by admin").strip()[:1000]
    db.session.add(FinancialAuditEvent(admin=current_user, event_type="expense_voided", entity_type="Expense", entity_id=expense.id, note=expense.correction_note))
    db.session.commit()
    flash("Expense voided with an audit note.", "success")
    return redirect(url_for("admin.finance"))


@admin_bp.route("/reconciliation")
@login_required
def reconciliation():
    q = request.args.get("q", "").strip()
    payment_status = request.args.get("payment_status", "").strip()
    method = request.args.get("method", "").strip()
    page = max(1, int(request.args.get("page", 1) or 1))
    query = Order.query
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Order.reference.ilike(like), Order.customer_name.ilike(like), Order.customer_phone.ilike(like), Order.payment_reference.ilike(like)))
    if payment_status:
        query = query.filter(Order.payment_status == payment_status)
    if method:
        query = query.join(PaymentAttempt).filter(PaymentAttempt.payment_method == method)
    pagination = query.order_by(Order.created_at.desc()).paginate(page=page, per_page=20, error_out=False)
    confirmed = Order.query.filter(Order.payment_status.in_(["Paid", "Partially refunded", "Refund requested", "Refund processing"])).all()
    refunds = RefundRequest.query.all()
    summary = {
        "confirmed_cents": sum(order.total_cents or 0 for order in confirmed),
        "pending_count": Order.query.filter(Order.payment_status.in_(["Awaiting payment", "Payment reported", "Processing"])).count(),
        "failed_count": Order.query.filter(Order.payment_status.in_(["Failed", "Cancelled"])).count(),
        "investigation_count": Order.query.filter(Order.payment_status.in_(["Unknown", "Reconciliation required"])).count(),
        "refunded_cents": sum(refund.amount_cents for refund in refunds if refund.status == "completed"),
        "refund_pending_count": sum(1 for refund in refunds if refund.status in {"requested", "processing"}),
    }
    attempts = PaymentAttempt.query.order_by(PaymentAttempt.created_at.desc()).limit(30).all()
    transactions = PaymentTransaction.query.order_by(PaymentTransaction.created_at.desc()).limit(30).all()
    refund_requests = RefundRequest.query.order_by(RefundRequest.created_at.desc()).limit(50).all()
    return render_template("admin/reconciliation.html", title="Payment reconciliation", orders=pagination.items, page=page, has_next=pagination.has_next, has_prev=pagination.has_prev, payment_statuses=PAYMENT_STATUSES, q=q, payment_status=payment_status, method=method, summary=summary, attempts=attempts, transactions=transactions, refund_requests=refund_requests, refundable_cents=refundable_cents)

@admin_bp.post("/reconciliation/orders/<int:order_id>/verify")
@login_required
def verify_payment(order_id):
    order = Order.query.get_or_404(order_id)
    amount = parse_money(request.form.get("amount"))
    receipt = request.form.get("receipt", "").strip()[:120]
    method = request.form.get("payment_method", "Manual M-Pesa").strip()[:40] or "Manual M-Pesa"
    reason = request.form.get("reason", "").strip()[:1000]
    if not receipt or amount is None or amount <= 0 or not reason:
        flash("Receipt, amount, and correction reason are required.", "error")
        return redirect(url_for("admin.reconciliation"))
    existing = PaymentTransaction.query.filter_by(mpesa_receipt=receipt).first()
    if existing and existing.order_id != order.id:
        order.payment_status = "Reconciliation required"
        db.session.add(FinancialAuditEvent(admin=current_user, event_type="duplicate_payment_detected", entity_type="Order", entity_id=order.id, note=f"Receipt {receipt} already belongs to another order"))
        db.session.commit()
        flash("That receipt is already attached to another order. This order was flagged for investigation.", "error")
        return redirect(url_for("admin.reconciliation"))
    transaction = existing or PaymentTransaction(order=order, provider=method, mpesa_receipt=receipt, amount_cents=amount, phone=order.customer_phone, transaction_time=datetime.utcnow(), status="verified")
    transaction.order = order
    transaction.amount_cents = amount
    transaction.discrepancy = "Amount differs from order total" if order.total_cents is not None and amount != order.total_cents else ""
    previous_payment_status = order.payment_status
    order.payment_status = "Paid" if not transaction.discrepancy else "Reconciliation required"
    attempt = order.payment_attempts[0] if order.payment_attempts else PaymentAttempt(order=order, expected_amount_cents=order.total_cents, customer_phone=order.customer_phone)
    attempt.status = "verified" if order.payment_status == "Paid" else "reconciliation_required"
    attempt.payment_method = method
    attempt.confirmed_at = datetime.utcnow()
    attempt.last_reconciled_at = datetime.utcnow()
    attempt.result_description = reason
    db.session.add(transaction)
    db.session.add(attempt)
    handle_order_payment_status_change(order, previous_payment_status, admin=current_user)
    db.session.add(FinancialAuditEvent(admin=current_user, event_type="payment_confirmed" if order.payment_status == "Paid" else "payment_investigation_required", entity_type="Order", entity_id=order.id, note=reason))
    settings = ShopSettings.query.first()
    if order.payment_status == "Paid" and settings:
        award_loyalty_for_order(order, settings, current_user)
    db.session.commit()
    if order.payment_status == "Paid":
        try:
            from app.services.customer_mail import notify_order_event
            notify_order_event(order, "payment_confirmed", f"payment-confirmed:{transaction.id}")
        except Exception:
            current_app.logger.error("Payment notification could not be prepared for order %s", order.id)
    flash("Payment outcome recorded with audit trail.", "success")
    return redirect(url_for("admin.reconciliation"))

@admin_bp.post("/reconciliation/orders/<int:order_id>/flag")
@login_required
def flag_payment(order_id):
    order = Order.query.get_or_404(order_id)
    note = request.form.get("note", "").strip()[:1000]
    if not note:
        flash("Add an investigation note.", "error")
        return redirect(url_for("admin.reconciliation"))
    order.payment_status = "Reconciliation required"
    attempt = order.payment_attempts[0] if order.payment_attempts else PaymentAttempt(order=order, expected_amount_cents=order.total_cents, customer_phone=order.customer_phone)
    attempt.status = "reconciliation_required"
    attempt.investigation_note = note
    attempt.last_reconciled_at = datetime.utcnow()
    db.session.add(attempt)
    db.session.add(FinancialAuditEvent(admin=current_user, event_type="payment_flagged", entity_type="Order", entity_id=order.id, note=note))
    db.session.commit()
    flash("Payment flagged for investigation.", "success")
    return redirect(url_for("admin.reconciliation"))

@admin_bp.post("/reconciliation/orders/<int:order_id>/refunds")
@login_required
def request_refund(order_id):
    order = Order.query.get_or_404(order_id)
    amount = parse_money(request.form.get("amount"))
    reason = request.form.get("reason", "").strip()[:255]
    if order.payment_status not in {"Paid", "Partially refunded"}:
        flash("Only verified paid orders can enter the refund workflow.", "error")
        return redirect(url_for("admin.reconciliation"))
    if amount is None or amount <= 0 or amount > refundable_cents(order):
        flash("Refund amount must be positive and within the remaining refundable amount.", "error")
        return redirect(url_for("admin.reconciliation"))
    if RefundRequest.query.filter_by(order_id=order.id, amount_cents=amount, reason=reason, status="requested").first():
        flash("A matching refund request is already awaiting processing.", "error")
        return redirect(url_for("admin.reconciliation"))
    refund = RefundRequest(order=order, amount_cents=amount, reason=reason or "Manual refund requested", status="requested", admin=current_user)
    previous_payment_status = order.payment_status
    order.payment_status = "Refund requested"
    handle_order_payment_status_change(order, previous_payment_status, admin=current_user)
    db.session.add(refund)
    db.session.add(FinancialAuditEvent(admin=current_user, event_type="refund_requested", entity_type="Order", entity_id=order.id, note=refund.reason))
    db.session.commit()
    flash("Refund request recorded. Process the actual M-Pesa reversal/manual refund outside the app, then update the status.", "success")
    return redirect(url_for("admin.reconciliation"))

@admin_bp.post("/reconciliation/refunds/<int:refund_id>")
@login_required
def update_refund(refund_id):
    refund = RefundRequest.query.get_or_404(refund_id)
    status = request.form.get("status", refund.status)
    reference = request.form.get("reference", "").strip()[:120]
    note = request.form.get("note", "").strip()[:1000]
    if status == "completed" and not reference:
        flash("A verified refund reference is required before marking a refund completed.", "error")
        return redirect(url_for("admin.reconciliation"))
    if status not in {"requested", "processing", "completed", "failed"}:
        flash("Choose a valid refund status.", "error")
        return redirect(url_for("admin.reconciliation"))
    previous_payment_status = refund.order.payment_status
    refund.status = status
    refund.reference = reference
    refund.note = note
    if status == "completed":
        refund.completed_at = datetime.utcnow()
        remaining = max(
            0,
            (refund.order.total_cents or 0) - order_refunded_cents(refund.order),
        )
        refund.order.payment_status = "Refunded" if remaining <= 0 else "Partially refunded"
    elif status == "processing":
        refund.order.payment_status = "Refund processing"
    elif status == "failed":
        refund.order.payment_status = "Refund failed"
    handle_order_payment_status_change(
        refund.order,
        previous_payment_status,
        admin=current_user,
    )
    db.session.add(FinancialAuditEvent(admin=current_user, event_type=f"refund_{status}", entity_type="RefundRequest", entity_id=refund.id, note=note))
    db.session.commit()
    if status == "completed":
        try:
            from app.services.customer_mail import notify_refund_completed
            notify_refund_completed(refund, f"refund-completed:{refund.id}")
        except Exception as exc:
            current_app.logger.error("refund_notification_queue_failed refund_id=%s error_type=%s", refund.id, type(exc).__name__)
    flash("Refund status updated.", "success")
    return redirect(url_for("admin.reconciliation"))
@admin_bp.route("/reports/sales.csv")
@login_required
def sales_csv():
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["reference", "created_at", "customer", "payment_status", "fulfilment_status", "total_cents"])
    for order in Order.query.order_by(Order.created_at.desc()).all():
        writer.writerow([order.reference, order.created_at.isoformat(), order.customer_name, order.payment_status, order.status, order.total_cents])
    return Response(output.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=fity-sales.csv"})





DATA_EXPORT_MAX_AGE_SECONDS = 24 * 60 * 60
DATA_CLEAR_CONFIRMATION = "CLEAR OPERATIONAL DATA"
DATA_CLEANUP_CATEGORIES = {
    "orders": {"label": "Orders and payment records", "tables": ("customer_order_link", "refund_request", "payment_transaction", "payment_attempt", "order_status_history", "order_item", "order")},
    "customers": {"label": "Customer accounts and verification data", "tables": ("customer_token", "customer_consent_event", "customer_notification", "customer_order_link", "email_campaign_recipient", "email_message", "referral_click", "customer_cart", "marketing_product_exposure", "customer_account", "customer_profile")},
    "customer_activity": {"label": "Reviews, enquiries, suggestions, and restock alerts", "tables": ("review", "product_enquiry", "product_suggestion", "restock_alert")},
    "referrals_loyalty": {"label": "Referrals and loyalty history", "tables": ("referral_click", "referral", "loyalty_transaction")},
    "finance_inventory": {"label": "Expenses and inventory movements", "tables": ("expense", "inventory_movement")},
    "email": {"label": "Email campaigns and message logs", "tables": ("email_campaign_recipient", "email_message", "email_campaign")},
    "audit": {"label": "Previous audit history and temporary login limits", "tables": ("financial_audit_event", "auth_rate_limit")},
    "products": {"label": "Product catalog, variants, uploaded images, and recommendation history", "tables": ("cart_add_count", "inventory_movement", "restock_alert", "marketing_product_exposure", "product_variant", "product_image", "product")},
}


def _share_card_cache_dir():
    return Path(current_app.instance_path) / "cache" / "product-share-cards"


def _admin_data_export_dir():
    folder = Path(current_app.instance_path) / "data_exports"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _collect_admin_data_records():
    """Serialize every mapped application table into a stable, JSON-safe snapshot."""
    from sqlalchemy import inspect

    inspector = inspect(db.engine)
    records = {}
    mappers = sorted(db.Model.registry.mappers, key=lambda mapper: mapper.local_table.name)
    for mapper in mappers:
        model = mapper.class_
        table_name = model.__tablename__
        if not inspector.has_table(table_name):
            continue
        primary_keys = list(mapper.primary_key)
        query = db.session.query(model)
        if primary_keys:
            query = query.order_by(*primary_keys)
        rows = query.all()
        records[table_name] = [
            {
                column.name: (
                    getattr(row, column.key).isoformat()
                    if hasattr(getattr(row, column.key), "isoformat")
                    else getattr(row, column.key)
                )
                for column in model.__table__.columns
            }
            for row in rows
        ]
    return records


def _admin_export_bytes(records, exported_at):
    payload = {
        "format": "fitystores-database-export-v1",
        "exported_at": exported_at,
        "records": records,
    }
    return json.dumps(
        payload,
        ensure_ascii=False,
        indent=2,
        default=lambda value: value.isoformat() if hasattr(value, "isoformat") else str(value),
    ).encode("utf-8")


def _collect_payment_proof_files(records):
    folder = Path(current_app.config["PAYMENT_PROOF_FOLDER"]).resolve()
    files = []
    order_rows = records.get("order", [])
    filenames = {row.get("payment_proof_filename") for row in order_rows if row.get("payment_proof_filename")}
    if folder.is_dir():
        for path in folder.iterdir():
            try:
                if path.is_file() and path.resolve().parent == folder:
                    filenames.add(path.name)
            except OSError:
                continue
    for filename in sorted(filenames):
        if Path(filename).name != filename:
            raise ValueError("Unsafe payment proof filename in order data")
        path = (folder / filename).resolve()
        if path.parent != folder:
            raise ValueError("Payment proof path escapes its configured folder")
        if path.is_file():
            data = path.read_bytes()
            files.append({"filename": filename, "sha256": hashlib.sha256(data).hexdigest(), "data": data})
        else:
            files.append({"filename": filename, "sha256": None, "data": None})
    return files


def _collect_product_image_files(records):
    """Collect local product images for the downloadable database archive."""
    folder = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    files = []
    for row in records.get("product_image", []):
        filename = row.get("filename")
        if not filename or filename.startswith("sample-") or row.get("cloudinary_public_id") or row.get("storage_backend") == "cloudinary":
            continue
        if Path(filename).name != filename:
            raise ValueError("Unsafe product image filename in catalog data")
        path = (folder / filename).resolve()
        if path.parent != folder:
            raise ValueError("Product image path escapes its configured folder")
        if path.is_file():
            data = path.read_bytes()
            files.append({"filename": filename, "sha256": hashlib.sha256(data).hexdigest(), "data": data})
        else:
            files.append({"filename": filename, "sha256": None, "data": None})
    return files


def _admin_export_archive(records, exported_at):
    database = _admin_export_bytes(records, exported_at)
    proof_files = _collect_payment_proof_files(records)
    product_images = _collect_product_image_files(records)
    manifest = {
        "format": "fitystores-data-archive-v1",
        "exported_at": exported_at,
        "database_sha256": hashlib.sha256(database).hexdigest(),
        "payment_proofs": [
            {"filename": item["filename"], "sha256": item["sha256"], "included": item["data"] is not None}
            for item in proof_files
        ],
        "product_images": [
            {"filename": item["filename"], "sha256": item["sha256"], "included": item["data"] is not None}
            for item in product_images
        ],
    }
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("database.json", database)
        bundle.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        for item in proof_files:
            if item["data"] is not None:
                bundle.writestr(f"payment_proofs/{item['filename']}", item["data"])
        for item in product_images:
            if item["data"] is not None:
                bundle.writestr(f"product_images/{item['filename']}", item["data"])
    return archive.getvalue()


def _valid_admin_data_export():
    metadata = session.get("admin_data_export") or {}
    export_id = metadata.get("id", "")
    exported_at = metadata.get("exported_at", 0)
    if not re.fullmatch(r"[a-f0-9]{32}", export_id):
        return None
    if not isinstance(exported_at, (int, float)) or datetime.utcnow().timestamp() - exported_at > DATA_EXPORT_MAX_AGE_SECONDS:
        return None
    path = _admin_data_export_dir() / f"{export_id}.zip"
    try:
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != metadata.get("sha256"):
            return None
        with zipfile.ZipFile(io.BytesIO(data), "r") as bundle:
            manifest = json.loads(bundle.read("manifest.json").decode("utf-8"))
            database = bundle.read("database.json")
        if manifest.get("format") != "fitystores-data-archive-v1":
            return None
        if hashlib.sha256(database).hexdigest() != manifest.get("database_sha256"):
            return None
        payload = json.loads(database.decode("utf-8"))
        if payload.get("format") != "fitystores-database-export-v1":
            return None
        return {
            "id": export_id,
            "exported_at": payload.get("exported_at"),
            "records": payload.get("records"),
            "payment_proofs": manifest.get("payment_proofs", []),
            "product_images": manifest.get("product_images", []),
        }
    except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile):
        return None


@admin_bp.route("/data", methods=["GET"])
@login_required
def data_management():
    export = _valid_admin_data_export()
    from app.services.share_cards import product_share_card_cache_count
    cache_count = product_share_card_cache_count(_share_card_cache_dir())
    all_clear_tables = set().union(*(set(category["tables"]) for category in DATA_CLEANUP_CATEGORIES.values()))
    clear_counts = {table: len(export["records"].get(table, [])) for table in all_clear_tables} if export else {}
    cleanup_categories = [{"key": key, "label": definition["label"], "tables": definition["tables"], "total": sum(clear_counts.get(table, 0) for table in definition["tables"])} for key, definition in DATA_CLEANUP_CATEGORIES.items()]
    return render_template(
        "admin/data.html",
        title="Data export and cleanup",
        export=export,
        export_max_age_hours=DATA_EXPORT_MAX_AGE_SECONDS // 3600,
        clear_confirmation=DATA_CLEAR_CONFIRMATION,
        clear_total=sum(clear_counts.values()),
        clear_counts=clear_counts,
        cleanup_categories=cleanup_categories,
        cache_count=cache_count,
    )


@admin_bp.post("/data/export")
@login_required
def export_admin_data():
    from datetime import timezone
    records = _collect_admin_data_records()
    exported_at = datetime.now(timezone.utc).isoformat()
    data = _admin_export_archive(records, exported_at)
    export_id = uuid4().hex
    path = _admin_data_export_dir() / f"{export_id}.zip"
    path.write_bytes(data)
    session["admin_data_export"] = {
        "id": export_id,
        "exported_at": datetime.utcnow().timestamp(),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    db.session.rollback()
    return send_file(
        io.BytesIO(data),
        mimetype="application/zip",
        as_attachment=True,
        download_name=f"fitystores-data-export-{datetime.utcnow().strftime('%Y%m%d-%H%M%S')}.zip",
        max_age=0,
    )


@admin_bp.post("/data/clear-cache")
@login_required
def clear_admin_cache():
    export = _valid_admin_data_export()
    if not export or request.form.get("export_id") != export["id"]:
        flash("Cache clear stopped: download a fresh data export first, then refresh this page.", "error")
        return redirect(url_for("admin.data_management"))
    if request.form.get("export_confirmed") != "yes":
        flash("Cache clear stopped: confirm that you downloaded the export first.", "error")
        return redirect(url_for("admin.data_management"))
    try:
        current_records = _collect_admin_data_records()
        current_proofs = _collect_payment_proof_files(current_records)
        proof_state = [{"filename": item["filename"], "sha256": item["sha256"], "included": item["data"] is not None} for item in current_proofs]
        if current_records != export["records"] or proof_state != export["payment_proofs"]:
            db.session.rollback()
            flash("Cache clear stopped: records or payment proof files changed after export. Download a fresh export first.", "error")
            return redirect(url_for("admin.data_management"))
        db.session.rollback()
        from app.services.share_cards import clear_product_share_card_cache
        cleared = clear_product_share_card_cache(_share_card_cache_dir())
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Admin product share-card cache clear failed")
        flash("Cache clear failed. No database records were changed.", "error")
        return redirect(url_for("admin.data_management"))
    flash(f"Cleared {cleared} cached product share-card image(s). Other records were not changed.", "success")
    return redirect(url_for("admin.data_management"))


from .email_studio import register_email_studio_routes
register_email_studio_routes(admin_bp)


@admin_bp.post("/data/clear")
@login_required
def clear_admin_data():
    export = _valid_admin_data_export()
    if not export or request.form.get("export_id") != export["id"]:
        flash("Cleanup stopped: download a fresh data export first, then refresh this page.", "error")
        return redirect(url_for("admin.data_management"))
    if request.form.get("export_confirmed") != "yes" or request.form.get("confirmation", "").strip() != DATA_CLEAR_CONFIRMATION:
        flash(f"Cleanup stopped: confirm the downloaded export and type {DATA_CLEAR_CONFIRMATION} exactly.", "error")
        return redirect(url_for("admin.data_management"))
    selected_categories = set(request.form.getlist("categories"))
    if len(selected_categories) != 1 or not selected_categories.issubset(DATA_CLEANUP_CATEGORIES):
        flash("Cleanup stopped: select exactly one valid data section. Sections must be cleared separately.", "error")
        return redirect(url_for("admin.data_management"))
    selected_tables = set().union(*(set(DATA_CLEANUP_CATEGORIES[key]["tables"]) for key in selected_categories))

    from app.models import (
        AuthRateLimit, CartAddCount, CustomerAccount, CustomerConsentEvent, CustomerOrderLink,
        CustomerCart, CustomerProfile, CustomerToken, EmailCampaign, EmailCampaignRecipient,
        EmailDraft, EmailMessage, Expense, FinancialAuditEvent, InventoryMovement,
        LoyaltyTransaction, Order, OrderItem, OrderStatusHistory, PaymentAttempt,
        MarketingProductExposure, PaymentTransaction, Product, ProductEnquiry, ProductImage, ProductSuggestion, ProductVariant, Referral,
        ReferralClick, RefundRequest, RestockAlert, Review,
    )
    try:
        current_records = _collect_admin_data_records()
        current_proofs = _collect_payment_proof_files(current_records)
        current_product_images = _collect_product_image_files(current_records)
        proof_state = [{"filename": item["filename"], "sha256": item["sha256"], "included": item["data"] is not None} for item in current_proofs]
        image_state = [{"filename": item["filename"], "sha256": item["sha256"], "included": item["data"] is not None} for item in current_product_images]
        if current_records != export["records"] or proof_state != export["payment_proofs"] or image_state != export.get("product_images", []):
            db.session.rollback()
            flash("Cleanup stopped: database records or payment proof files changed after export. Download a fresh export and review it before retrying.", "error")
            return redirect(url_for("admin.data_management"))

        delete_models = [
            CartAddCount, CustomerCart, MarketingProductExposure, EmailCampaignRecipient,
            EmailMessage, CustomerToken, CustomerConsentEvent, CustomerOrderLink,
            ReferralClick, RefundRequest, PaymentTransaction,
            PaymentAttempt, OrderStatusHistory, OrderItem, Referral,
            LoyaltyTransaction, InventoryMovement, Review, ProductEnquiry,
            ProductSuggestion, RestockAlert, Expense, FinancialAuditEvent,
            EmailCampaign, Order, CustomerProfile, CustomerAccount, AuthRateLimit,
        ]
        from sqlalchemy import inspect
        inspector = inspect(db.engine)
        order_proof_filenames = {row.get("payment_proof_filename") for row in export["records"].get("order", []) if row.get("payment_proof_filename")} if "orders" in selected_categories else set()
        deleted = {}
        updated = {}
        if "orders" in selected_categories:
            order_ids = [row["id"] for row in export["records"].get("order", [])]
            if order_ids:
                updated["email_draft_order_links_detached"] = EmailDraft.query.filter(EmailDraft.order_id.in_(order_ids)).update(
                    {EmailDraft.order_id: None}, synchronize_session=False
                )
                updated["email_message_order_links_detached"] = EmailMessage.query.filter(EmailMessage.order_id.in_(order_ids)).update(
                    {EmailMessage.order_id: None}, synchronize_session=False
                )
                updated["referral_order_links_detached"] = Referral.query.filter(Referral.qualifying_order_id.in_(order_ids)).update(
                    {Referral.qualifying_order_id: None}, synchronize_session=False
                )
                updated["loyalty_order_links_detached"] = LoyaltyTransaction.query.filter(LoyaltyTransaction.order_id.in_(order_ids)).update(
                    {LoyaltyTransaction.order_id: None}, synchronize_session=False
                )
        if "customers" in selected_categories:
            account_ids = [row["id"] for row in export["records"].get("customer_account", [])]
            if account_ids:
                cart_ids = [row["id"] for row in export["records"].get("customer_cart", [])]
                if cart_ids:
                    updated["email_draft_cart_links_detached"] = EmailDraft.query.filter(EmailDraft.cart_id.in_(cart_ids)).update(
                        {EmailDraft.cart_id: None}, synchronize_session=False
                    )
                updated["email_draft_customer_recipients_cleared"] = EmailDraft.query.filter(EmailDraft.account_ids_json != "[]").update(
                    {EmailDraft.account_ids_json: "[]"}, synchronize_session=False
                )
                updated["review_customer_links_detached"] = Review.query.filter(Review.customer_account_id.in_(account_ids)).update(
                    {Review.customer_account_id: None}, synchronize_session=False
                )
        for model in delete_models:
            if model.__tablename__ not in selected_tables:
                continue
            if not inspector.has_table(model.__tablename__):
                continue
            query = db.session.query(model)
            deleted[model.__tablename__] = query.count()
            query.delete(synchronize_session=False)

        if "products" in selected_categories:
            product_ids = [row["id"] for row in export["records"].get("product", [])]
            variant_ids = [row["id"] for row in export["records"].get("product_variant", [])]
            if product_ids:
                order_items = OrderItem.query.filter(OrderItem.product_id.in_(product_ids))
                updated["order_item_product_links_detached"] = order_items.update(
                    {OrderItem.product_id: None, OrderItem.variant_id: None}, synchronize_session=False
                )
                if variant_ids:
                    updated["order_item_variant_links_detached"] = OrderItem.query.filter(OrderItem.variant_id.in_(variant_ids)).update(
                        {OrderItem.variant_id: None}, synchronize_session=False
                    )
                updated["review_product_links_detached"] = Review.query.filter(Review.product_id.in_(product_ids)).update(
                    {Review.product_id: None}, synchronize_session=False
                )
                updated["enquiry_product_links_detached"] = ProductEnquiry.query.filter(ProductEnquiry.product_id.in_(product_ids)).update(
                    {ProductEnquiry.product_id: None}, synchronize_session=False
                )
                if "inventory_movement" not in deleted:
                    deleted["inventory_movement"] = InventoryMovement.query.filter(InventoryMovement.product_id.in_(product_ids)).count()
                    InventoryMovement.query.filter(InventoryMovement.product_id.in_(product_ids)).delete(synchronize_session=False)
                if "restock_alert" not in deleted:
                    deleted["restock_alert"] = RestockAlert.query.filter(RestockAlert.product_id.in_(product_ids)).count()
                    RestockAlert.query.filter(RestockAlert.product_id.in_(product_ids)).delete(synchronize_session=False)
                deleted["product_variant"] = ProductVariant.query.filter(ProductVariant.product_id.in_(product_ids)).count()
                ProductVariant.query.filter(ProductVariant.product_id.in_(product_ids)).delete(synchronize_session=False)
                deleted["product_image"] = ProductImage.query.filter(ProductImage.product_id.in_(product_ids)).count()
                ProductImage.query.filter(ProductImage.product_id.in_(product_ids)).delete(synchronize_session=False)
                deleted["product"] = Product.query.filter(Product.id.in_(product_ids)).count()
                Product.query.filter(Product.id.in_(product_ids)).delete(synchronize_session=False)

        db.session.add(FinancialAuditEvent(
            admin_id=current_user.id,
            event_type="operational_data_cleared",
            entity_type="DatabaseExport",
            note=json.dumps({"export_id": export["id"], "deleted_counts": deleted, "updated_links": updated}, sort_keys=True),
        ))
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        current_app.logger.exception("Admin operational data cleanup failed; transaction rolled back")
        flash(f"Cleanup failed ({type(exc).__name__}) and was rolled back. No records were cleared; check the server log for details.", "error")
        return redirect(url_for("admin.data_management"))

    proof_folder = Path(current_app.config["PAYMENT_PROOF_FOLDER"]).resolve()
    failed_proof_deletes = 0
    for item in current_proofs:
        if item["filename"] not in order_proof_filenames:
            continue
        if item["data"] is None:
            continue
        proof_path = (proof_folder / item["filename"]).resolve()
        if proof_path.parent != proof_folder:
            failed_proof_deletes += 1
            continue
        try:
            proof_path.unlink(missing_ok=True)
        except OSError:
            failed_proof_deletes += 1
            current_app.logger.exception("Could not remove archived payment proof %s", item["filename"])
    failed_image_deletes = 0
    if "products" in selected_categories:
        upload_folder = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
        for item in current_product_images:
            if item["data"] is None:
                continue
            image_path = (upload_folder / item["filename"]).resolve()
            if image_path.parent != upload_folder:
                failed_image_deletes += 1
                continue
            try:
                image_path.unlink(missing_ok=True)
            except OSError:
                failed_image_deletes += 1
                current_app.logger.exception("Could not remove archived product image %s", item["filename"])
    session.pop("admin_data_export", None)
    try:
        (_admin_data_export_dir() / f"{export['id']}.zip").unlink(missing_ok=True)
    except OSError:
        current_app.logger.warning("Could not remove consumed data export %s", export["id"])
    labels = ", ".join(DATA_CLEANUP_CATEGORIES[key]["label"] for key in DATA_CLEANUP_CATEGORIES if key in selected_categories)
    message = f"Removed {sum(deleted.values())} record(s) from {labels} after matching the verified export. Admin accounts, category definitions, shop settings, and a cleanup audit entry were preserved."
    warnings = []
    if failed_proof_deletes:
        warnings.append(f"{failed_proof_deletes} archived payment proof file(s) could not be removed from the server")
    if failed_image_deletes:
        warnings.append(f"{failed_image_deletes} archived local product image(s) could not be removed from the server")
    if warnings:
        flash(message + ". Cleanup note: " + "; ".join(warnings) + ".", "warning")
    else:
        flash(message, "success")
    return redirect(url_for("admin.data_management"))


from app.admin.sponsor_logos import register_sponsor_logo_routes

register_sponsor_logo_routes(
    admin_bp,
    validate_image_bytes=validate_image_bytes,
    store_admin_image_upload=store_admin_image_upload,
    cleanup_admin_image_upload=cleanup_admin_image_upload,
)

from app.admin.storefront_banners import register_storefront_banner_routes

register_storefront_banner_routes(
    admin_bp,
    validate_image_bytes=validate_storefront_banner_image_bytes,
    store_admin_image_upload=store_admin_image_upload,
    cleanup_admin_image_upload=cleanup_admin_image_upload,
)
