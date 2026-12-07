from __future__ import annotations

import csv
import logging
import re
import unicodedata
import warnings
from io import BytesIO, StringIO
from html import escape as escape_html, unescape as unescape_html
from datetime import date, datetime, timedelta
from pathlib import Path
from secrets import token_urlsafe
from uuid import NAMESPACE_URL, UUID, uuid5

from email_validator import EmailNotValidError, validate_email
from itsdangerous import BadSignature, URLSafeTimedSerializer
from PIL import Image, ImageOps, UnidentifiedImageError
from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from flask_login import current_user, login_required
from sqlalchemy import case, func, inspect, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import joinedload, selectinload, undefer
from werkzeug.utils import secure_filename

from app.extensions import db, socketio
from app.models import (
    AdminUser,
    EmailMessage,
    Order,
    OrderItem,
    Product,
    SupportAttachment,
    SupportAgentPresence,
    SupportAgentInvitation,
    SupportAuditEvent,
    SupportConversation,
    SupportInternalNote,
    SupportMessage,
    SupportBotInteraction,
    SupportBotConfiguration,
    SupportBotFAQ,
    SupportBotFAQVariation,
    SupportBotKnowledgeAudit,
    SupportBotKnowledgeRelationship,
    SupportBotMessageFeedback,
    SupportBotUnknownQuestion,
)
from app.services.customer_mail import deliver_email, queue_email
from app.services.support_chat import (
    PRESENCE_FRESHNESS,
    ORDER_CONFIRMATION_ACCEPTED_MARKER,
    ORDER_CONFIRMATION_PROMPT_MARKER,
    ORDER_DETAILS_SHARED_MARKER,
    ORDER_SATISFACTION_PROMPT_MARKER,
    ORDER_SATISFIED_MARKER,
    ORDER_SUPPORT_HANDOFF_MARKER,
    SUPPORT_TOPICS,
    allow_support_action,
    can_access_support_conversation,
    conversation_payload,
    conversation_room,
    current_admin,
    current_customer,
    message_payload,
    owns_conversation,
    presence_is_fresh,
    support_bot_opening,
    support_order_detail_guidance,
    support_order_detail_prompt,
    support_order_confirmation_replies,
    support_order_details_replies,
    support_order_handoff_replies,
    support_order_detail_step,
    support_order_details_help_requested,
    support_conversation_customer_name,
)
from app.services.support_bot_knowledge import (
    answer_support_question,
    current_support_bot_trace,
    redact_support_text,
    support_bot_context_reset_requested,
    support_bot_handover_offered,
    support_human_handover_cancel_requested,
    support_human_handover_requested,
    support_bot_retry_quick_replies,
    support_bot_should_close_conversation,
    support_waiting_frustration_requested,
    update_unknown_question_status,
)
from app.services.support_bot_engine import (
    SupportBotProviderError,
    invalidate_knowledge_cache,
    provider_status,
    reindex_active_knowledge,
    normalized_text,
    retrieval_diagnostics,
    safe_configuration,
    safe_provider_text,
)
from app.services.support_bot_knowledge_admin import (
    add_knowledge_audit,
    find_active_variation_conflicts,
    preview_support_knowledge_matches,
    sync_faq_variations,
)
from app.services.orders import order_progress_steps
from app.services.product_images import (
    product_display_image,
    product_image_alt,
    product_image_url,
)
from app.services.whatsapp import LOCAL_CONTACT_NUMBER, clean_phone

logger = logging.getLogger(__name__)
support_bp = Blueprint("support", __name__, url_prefix="/support")
support_admin_bp = Blueprint("support_admin", __name__, url_prefix="/admin/support")
_MESSAGE_ID_PATTERN = re.compile(r"^[0-9a-fA-F-]{36}$")
_SUPPORT_ATTACHMENT_MAX_BYTES = 3 * 1024 * 1024
_SUPPORT_IMAGE_MAX_PIXELS = 20_000_000
_SUPPORT_IMAGE_PREVIEW_SIZE = (960, 960)
_SUPPORT_FAQ_CSV_MAX_BYTES = 256 * 1024
_SUPPORT_FAQ_CSV_REQUIRED_FIELDS = (
    "title",
    "topic",
    "question",
    "variations",
    "keywords",
    "answer",
    "language",
    "priority",
)
_SUPPORT_FAQ_CSV_FIELDS = _SUPPORT_FAQ_CSV_REQUIRED_FIELDS + ("action",)
_SUPPORT_FAQ_CSV_PREVIEW_MAX_AGE = 30 * 60
_SUPPORT_WAIT_INTERVAL = timedelta(minutes=2)
_SUPPORT_WAIT_MESSAGES = (
    "We're still here! Our support team is taking a little longer to respond. "
    "Thank you for your patience. We'll be with you shortly!",
    "Thank you for waiting! We haven't forgotten about you. Your conversation is "
    "still active, and we're working to assist you.",
    "We appreciate your patience! Please stay with us. A member of our team will "
    "respond as soon as possible.",
)
_SUPPORT_ATTACHMENT_TYPES = {
    ".csv": ("text/csv", None),
    ".jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    ".jpg": ("image/jpeg", b"\xff\xd8\xff"),
    ".pdf": ("application/pdf", b"%PDF-"),
    ".png": ("image/png", b"\x89PNG\r\n\x1a\n"),
    ".txt": ("text/plain", None),
    ".webp": ("image/webp", None),
}
_SUPPORT_IMAGE_FORMATS = {
    "image/jpeg": "JPEG",
    "image/png": "PNG",
    "image/webp": "WEBP",
}


@support_bp.after_request
def prevent_support_api_caching(response):
    response.headers["Cache-Control"] = "no-store"
    return response


@support_admin_bp.after_request
def prevent_support_admin_caching(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response


@support_bp.errorhandler(413)
def support_upload_too_large(_error):
    return jsonify(
        {
            "error": (
                "Attachments must be 3 MB or smaller. Large photos are reduced "
                "automatically; try a smaller image if it still exceeds the limit."
            )
        }
    ), 413


def _support_identity() -> str:
    customer = current_customer()
    return f"customer:{customer.id}" if customer else "customer:missing"


def _new_or_existing_conversation(
    topic: str,
    customer,
    first_name: str,
    last_name: str,
):
    identity_filter = SupportConversation.account_id == customer.id
    existing = SupportConversation.query.filter(
        identity_filter,
        SupportConversation.status != "closed",
    ).order_by(SupportConversation.created_at.desc()).first()
    if existing:
        existing.topic = topic
        existing.customer_first_name = first_name
        existing.customer_last_name = last_name
        existing.updated_at = datetime.utcnow()
        db.session.commit()
        return existing, False

    conversation = SupportConversation(
        public_id=token_urlsafe(18),
        account_id=customer.id,
        customer_first_name=first_name,
        customer_last_name=last_name,
        topic=topic,
        status="waiting",
        last_message_at=datetime.utcnow(),
    )
    db.session.add(conversation)
    try:
        db.session.commit()
        return conversation, True
    except IntegrityError:
        db.session.rollback()
        raced = SupportConversation.query.filter(
            identity_filter,
            SupportConversation.status != "closed",
        ).order_by(SupportConversation.created_at.desc()).first()
        if raced:
            raced.topic = topic
            raced.customer_first_name = first_name
            raced.customer_last_name = last_name
            db.session.commit()
            return raced, False
        raise


def _valid_message_id(value: str) -> bool:
    if not _MESSAGE_ID_PATTERN.fullmatch(value):
        return False
    try:
        UUID(value)
    except ValueError:
        return False
    return True


def _clean_chat_name(value) -> str:
    return " ".join(str(value or "").split())[:80]


def _attachment_matches(existing: SupportMessage, attachment: dict | None) -> bool:
    if not attachment:
        return existing.attachment is None
    return bool(
        existing.attachment
        and existing.attachment.filename == attachment["filename"]
        and existing.attachment.size_bytes == attachment["size_bytes"]
    )


def _queue_support_notice(conversation: SupportConversation, first_message: SupportMessage) -> None:
    recipient = (current_app.config.get("SUPPORT_EMAIL") or "").strip()
    if not recipient:
        conversation.notification_status = "not_configured"
        db.session.commit()
        return
    if conversation.notification_status == "queued":
        return
    try:
        recipient = validate_email(recipient, check_deliverability=False).normalized
    except EmailNotValidError:
        conversation.notification_status = "failed"
        db.session.commit()
        logger.error("support_notice_recipient_invalid conversation_id=%s", conversation.id)
        return

    support_url = (
        (current_app.config.get("PUBLIC_BASE_URL") or "https://fitystore.top").rstrip("/")
        + url_for("support_admin.dashboard", conversation=conversation.public_id)
    )
    message_preview = first_message.body[:500]
    customer_name = (
        f"{conversation.customer_first_name} {conversation.customer_last_name}".strip()
    )
    customer_email = conversation.account.email if conversation.account else ""
    safe_preview = escape_html(message_preview)
    safe_url = escape_html(support_url, quote=True)
    safe_name = escape_html(customer_name)
    safe_email = escape_html(customer_email)
    try:
        notice = queue_email(
            recipient,
            f"New FityStores support message: {SUPPORT_TOPICS[conversation.topic]}",
            "support_request",
            f"support_request:{conversation.public_id}",
            html_body=(
                "<p>A customer has sent a message to FityStores support.</p>"
                f"<p>Customer: {safe_name} ({safe_email})</p>"
                f"<p>Topic: {SUPPORT_TOPICS[conversation.topic]}</p>"
                f"<p>Message: {safe_preview}</p>"
                f'<p><a href="{safe_url}">Open this conversation in the FityStores support inbox</a></p>'
            ),
            text_body=(
                "A customer has sent a message to FityStores support.\n"
                f"Customer: {customer_name} ({customer_email})\n"
                f"Topic: {SUPPORT_TOPICS[conversation.topic]}\n"
                f"Message: {message_preview}\n"
                f"Open this conversation in the FityStores support inbox: {support_url}"
            ),
            commit=False,
        )
        conversation.notification_status = "queued"
        db.session.commit()
        if notice.status == "queued":
            app = current_app._get_current_object()
            try:
                socketio.start_background_task(
                    _dispatch_support_notice,
                    app,
                    notice.id,
                )
            except Exception:
                logger.exception(
                    "support_notice_background_dispatch_start_failed conversation_id=%s",
                    conversation.id,
                )
    except (SQLAlchemyError, ValueError):
        db.session.rollback()
        logger.exception("support_notice_enqueue_failed conversation_id=%s", conversation.id)
        db.session.execute(
            update(SupportConversation)
            .where(SupportConversation.id == conversation.id)
            .values(notification_status="failed", updated_at=datetime.utcnow())
        )
        db.session.commit()


def _dispatch_support_notice(app, message_id: int) -> None:
    with app.app_context():
        try:
            notice = db.session.get(EmailMessage, message_id)
            if notice and notice.status == "queued":
                deliver_email(notice)
        except Exception:
            db.session.rollback()
            logger.exception("support_notice_background_dispatch_failed message_id=%s", message_id)
        finally:
            db.session.remove()


def _find_owned_conversation(public_id: str) -> SupportConversation:
    conversation = SupportConversation.query.filter_by(public_id=public_id).first()
    if not conversation or not owns_conversation(conversation):
        abort(404)
    return conversation


def _emit_message(conversation: SupportConversation, message: SupportMessage) -> None:
    payload = message_payload(message)
    payload.update(_assistant_action_payload(message))
    socketio.emit(
        "message",
        payload,
        to=conversation_room(conversation),
        namespace="/support",
    )
    socketio.emit(
        "queue_update",
        {
            "conversation_id": conversation.public_id,
            "status": conversation.status,
            "escalation_requested": conversation.escalation_requested_at is not None,
            "last_message": payload,
        },
        to="support-agents",
        namespace="/support",
    )


def _store_message(
    conversation: SupportConversation,
    body: str,
    client_message_id: str,
    *,
    sender_type: str,
    sender_name: str,
    sender_account_id: int | None = None,
    sender_admin_id: int | None = None,
    attachment: dict | None = None,
):
    existing = SupportMessage.query.filter_by(
        conversation_id=conversation.id,
        client_message_id=client_message_id,
    ).first()
    if existing:
        if existing.sender_type != sender_type or existing.body != body:
            return None, False
        if not _attachment_matches(existing, attachment):
            return None, False
        return existing, False

    message = SupportMessage(
        conversation_id=conversation.id,
        sender_type=sender_type,
        sender_name=sender_name[:100],
        sender_account_id=sender_account_id,
        sender_admin_id=sender_admin_id,
        client_message_id=client_message_id,
        body=body,
    )
    conversation.last_message_at = datetime.utcnow()
    db.session.add(message)
    if attachment:
        message.attachment = SupportAttachment(
            filename=attachment["filename"],
            content_type=attachment["content_type"],
            size_bytes=attachment["size_bytes"],
            data=attachment["data"],
        )
    try:
        db.session.commit()
        return message, True
    except IntegrityError:
        db.session.rollback()
        existing = SupportMessage.query.filter_by(
            conversation_id=conversation.id,
            client_message_id=client_message_id,
        ).first()
        if (
            existing
            and existing.sender_type == sender_type
            and existing.body == body
            and _attachment_matches(existing, attachment)
        ):
            return existing, False
        raise


def _read_support_attachment(uploaded) -> tuple[dict | None, str | None]:
        if not uploaded or not uploaded.filename:
            return None, None
        filename = secure_filename(Path(uploaded.filename).name)[:180]
        extension = Path(filename).suffix.lower()
        file_type = _SUPPORT_ATTACHMENT_TYPES.get(extension)
        if not filename or not file_type:
            return None, "Attach a PDF, PNG, JPG, WEBP, TXT, or CSV file."
        data = uploaded.stream.read(_SUPPORT_ATTACHMENT_MAX_BYTES + 1)
        if not data:
            return None, "The selected attachment is empty."
        if len(data) > _SUPPORT_ATTACHMENT_MAX_BYTES:
            return None, (
                "Attachments must be 3 MB or smaller. Large photos are reduced "
                "automatically; try a smaller image if it still exceeds the limit."
            )

        content_type, signature = file_type
        if signature and not data.startswith(signature):
            return None, "The attachment contents do not match the selected file type."
        if extension == ".webp" and not (
            len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
        ):
            return None, "The attachment contents do not match the selected file type."
        if content_type in _SUPPORT_IMAGE_FORMATS:
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error", Image.DecompressionBombWarning)
                    with Image.open(BytesIO(data)) as image:
                        if (
                            image.format != _SUPPORT_IMAGE_FORMATS[content_type]
                            or image.width * image.height > _SUPPORT_IMAGE_MAX_PIXELS
                        ):
                            return None, "Choose a valid image smaller than 20 megapixels."
                        image.verify()
            except (
                Image.DecompressionBombError,
                Image.DecompressionBombWarning,
                UnidentifiedImageError,
                OSError,
                ValueError,
            ):
                return None, "The selected image is invalid or too large to preview."
        if extension in {".txt", ".csv"}:
            try:
                data.decode("utf-8")
            except UnicodeDecodeError:
                return None, "Text and CSV attachments must use UTF-8 encoding."
        return {
            "filename": filename,
            "content_type": content_type,
            "size_bytes": len(data),
            "data": data,
        }, None


def _message_request_data() -> tuple[str, str, dict | None, str | None, int | None]:
        if request.mimetype == "multipart/form-data":
            body = str(request.form.get("body") or "").strip()
            client_message_id = str(request.form.get("client_message_id") or "").strip()
            raw_selected_faq_id = request.form.get("selected_faq_id")
            attachment, error_message = _read_support_attachment(request.files.get("attachment"))
        else:
            payload = request.get_json(silent=True) or {}
            body = str(payload.get("body") or "").strip()
            client_message_id = str(payload.get("client_message_id") or "").strip()
            raw_selected_faq_id = payload.get("selected_faq_id")
            attachment, error_message = None, None
        selected_faq_id = None
        if raw_selected_faq_id not in (None, ""):
            if isinstance(raw_selected_faq_id, bool):
                return body, client_message_id, None, "Choose a valid knowledge topic.", None
            try:
                selected_faq_id = int(raw_selected_faq_id)
            except (TypeError, ValueError):
                return body, client_message_id, None, "Choose a valid knowledge topic.", None
            if selected_faq_id < 1:
                return body, client_message_id, None, "Choose a valid knowledge topic.", None
            if attachment:
                return (
                    body,
                    client_message_id,
                    None,
                    "A knowledge topic cannot be selected with an attachment.",
                    None,
                )
        if error_message:
            return body, client_message_id, None, error_message, None
        if not body and not attachment:
            return (
                body,
                client_message_id,
                None,
                "Write a message or choose a file to attach.",
                None,
            )
        if not body:
            body = "Shared an attachment."
        return body, client_message_id, attachment, None, selected_faq_id


def _store_bot_message(
    conversation: SupportConversation,
    body: str,
    triggering_message_id: str,
) -> tuple[SupportMessage, bool]:
    bot_message_id = _bot_message_id_for_trigger(conversation, triggering_message_id)
    message, created = _store_message(
        conversation,
        body,
        bot_message_id,
        sender_type="agent",
        sender_name="FityStores Assistant",
    )
    if message:
        _record_support_bot_interaction(
            conversation,
            triggering_message_id,
            message,
        )
    return message, created


def _record_support_bot_interaction(
    conversation: SupportConversation,
    triggering_message_id: str,
    bot_message: SupportMessage,
) -> None:
    try:
        customer_message = SupportMessage.query.filter_by(
            conversation_id=conversation.id,
            client_message_id=triggering_message_id,
            sender_type="customer",
        ).first()
        if not customer_message or SupportBotInteraction.query.filter_by(
            customer_message_id=customer_message.id
        ).first():
            return

        trace = current_support_bot_trace()
        confidence = float(trace.get("confidence") or 0)
    except (TypeError, ValueError):
        confidence = 0.0
        trace = current_support_bot_trace()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception(
            "support_bot_interaction_lookup_failed conversation_id=%s",
            conversation.id,
        )
        return
    retrieved_faq_ids = [
        faq_id
        for faq_id in trace.get("retrieved_faq_ids", [])
        if isinstance(faq_id, int) and faq_id > 0
    ][:10]
    live_data_sources = [
        str(source)[:40]
        for source in trace.get("live_data_sources", [])
        if isinstance(source, str)
    ][:10]
    valid_topics = {
        "general", "orders", "payments", "delivery", "returns", "products"
    }
    interaction_values = {
        "conversation_id": conversation.id,
        "customer_message_id": customer_message.id,
        "bot_message_id": bot_message.id,
        "topic": (
            trace.get("topic")
            if trace.get("topic") in valid_topics
            else conversation.topic
        ),
        "detected_intent": str(trace.get("detected_intent") or "general")[:40],
        "language": str(trace.get("language") or "unknown")[:16],
        "confidence": max(0.0, min(1.0, confidence)),
        "retrieved_faq_ids": retrieved_faq_ids,
        "resolved_faq_id": (
            trace.get("resolved_faq_id")
            if isinstance(trace.get("resolved_faq_id"), int)
            and trace.get("resolved_faq_id") > 0
            else None
        ),
        "live_data_sources": live_data_sources,
        "response_source": str(trace.get("response_source") or "template")[:32],
        "fallback_reason": str(trace.get("fallback_reason") or "")[:120],
        "latency_ms": max(0, int(trace.get("latency_ms") or 0)),
        "escalated": bool(trace.get("escalated")),
    }
    resolution_details = trace.get("segments")
    if isinstance(resolution_details, dict):
        try:
            interaction_columns = {
                column["name"]
                for column in inspect(db.engine).get_columns(
                    SupportBotInteraction.__tablename__
                )
            }
        except SQLAlchemyError:
            logger.exception(
                "support_bot_interaction_schema_inspection_failed conversation_id=%s",
                conversation.id,
            )
            interaction_columns = set()
        if "resolution_details" in interaction_columns:
            interaction_values["resolution_details"] = resolution_details
    interaction = SupportBotInteraction(**interaction_values)
    db.session.add(interaction)
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception(
            "support_bot_interaction_record_failed conversation_id=%s",
            conversation.id,
        )


def _bot_message_id_for_trigger(
    conversation: SupportConversation,
    triggering_message_id: str,
) -> str:
    namespace = uuid5(NAMESPACE_URL, str(current_app.secret_key))
    return str(uuid5(
        namespace,
        f"support-bot:{conversation.public_id}:{triggering_message_id}",
    ))


def _bot_message_for_trigger(
    conversation: SupportConversation,
    triggering_message_id: str,
) -> SupportMessage | None:
    return SupportMessage.query.filter_by(
        conversation_id=conversation.id,
        client_message_id=_bot_message_id_for_trigger(conversation, triggering_message_id),
    ).first()


def _latest_order_detail_step(conversation: SupportConversation) -> str | None:
    latest_bot_message = _latest_assistant_message(conversation)
    return support_order_detail_step(latest_bot_message.body if latest_bot_message else "")


def _latest_assistant_message(conversation: SupportConversation) -> SupportMessage | None:
    return SupportMessage.query.filter(
        SupportMessage.conversation_id == conversation.id,
        SupportMessage.sender_type == "agent",
        SupportMessage.sender_admin_id.is_(None),
        SupportMessage.sender_name == "FityStores Assistant",
    ).order_by(SupportMessage.id.desc()).first()


def _latest_order_followup_stage(conversation: SupportConversation) -> str | None:
    latest_bot_message = _latest_assistant_message(conversation)
    if not latest_bot_message:
        return None
    if ORDER_CONFIRMATION_ACCEPTED_MARKER in latest_bot_message.body:
        return "satisfaction"
    if ORDER_SATISFACTION_PROMPT_MARKER in latest_bot_message.body:
        return "satisfaction"
    if (
        ORDER_DETAILS_SHARED_MARKER in latest_bot_message.body
        or ORDER_CONFIRMATION_PROMPT_MARKER in latest_bot_message.body
    ):
        return "confirmation"
    return None


def _order_decision(body: str) -> bool | None:
    normalized = (body or "").casefold().replace("’", "'")
    normalized = normalized.replace("don't", "dont").replace("do not", "dont")
    normalized = " ".join(re.sub(r"[^a-z0-9]+", " ", normalized).split())
    affirmative = {
        "yes",
        "y",
        "ys",
        "es",
        "yeah",
        "yep",
        "correct",
        "satisfied",
        "im satisfied",
        "i am satisfied",
        "happy",
    }
    negative = {
        "no",
        "n",
        "nope",
        "i dont",
        "i dont think",
        "i dont think so",
        "not satisfied",
        "im not satisfied",
        "not happy",
        "im not happy",
        "still need help",
        "need help",
        "not my order",
        "wrong order",
        "incorrect",
    }
    if normalized in affirmative or normalized.startswith(("yes ", "yeah ", "yep ")):
        return True
    if normalized in negative or normalized.startswith(
        (
            "no ",
            "nope ",
            "i dont ",
            "not satisfied ",
            "im not satisfied ",
            "not happy ",
            "im not happy ",
            "still need help ",
            "need help ",
            "not my order ",
            "wrong order ",
            "incorrect ",
        )
    ):
        return False
    return None


def _order_confirmation_prompt() -> str:
    return (
        f"{ORDER_CONFIRMATION_PROMPT_MARKER}\n"
        "Does this look like the correct order? Reply Yes if it is, or No if it isn’t."
    )


def _order_satisfaction_question() -> str:
    return (
        "Are you satisfied with this order update? Reply Yes if you’re satisfied, or "
        "No if you’d like customer care to help."
    )


def _order_satisfaction_prompt() -> str:
    return f"{ORDER_SATISFACTION_PROMPT_MARKER}\n{_order_satisfaction_question()}"


def _order_confirmation_reply(body: str) -> tuple[str, list[dict[str, str]], bool]:
    is_correct = _order_decision(body)
    if is_correct is True:
        return (
            f"{ORDER_CONFIRMATION_ACCEPTED_MARKER}\n"
            f"Thanks for confirming. {_order_satisfaction_question()}",
            support_order_details_replies(),
            False,
        )
    if is_correct is False:
        return (
            f"{ORDER_SUPPORT_HANDOFF_MARKER}\n"
            "I’m sorry this doesn’t look like the correct order. I’ll connect you with "
            "customer care to verify it. Please wait while I get someone to help.",
            support_order_handoff_replies(),
            True,
        )
    return (
        _order_confirmation_prompt(),
        support_order_confirmation_replies(),
        False,
    )


def _order_satisfaction_reply(
    body: str,
) -> tuple[str, list[dict[str, str]], bool, bool]:
    is_satisfied = _order_decision(body)
    if is_satisfied is True:
        return (
            f"{ORDER_SATISFIED_MARKER}\n"
            "Thank you for confirming. I’m glad I could help. Please rate your support "
            "experience below.",
            [],
            False,
            True,
        )
    if is_satisfied is False:
        return (
            f"{ORDER_SUPPORT_HANDOFF_MARKER}\n"
            "I understand. I’ll connect you with customer care now. Please wait while "
            "I get someone to help.",
            support_order_handoff_replies(),
            True,
            False,
        )
    return (
        _order_satisfaction_prompt(),
        support_order_details_replies(),
        False,
        False,
    )


def _parse_order_reference(value: str) -> str | None:
    reference = re.sub(
        r"^(?:order\s*(?:reference|ref)\s*[:#-]\s*)",
        "",
        value.strip(),
        flags=re.IGNORECASE,
    )
    if not re.fullmatch(r"[A-Za-z0-9-]{1,24}", reference):
        return None
    return reference.upper()


def _parse_private_tracking_code(value: str) -> str | None:
    tracking_code = re.sub(
        r"^(?:private\s+tracking\s+code|tracking\s+code)\s*[:#-]\s*",
        "",
        value.strip(),
        flags=re.IGNORECASE,
    )
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", tracking_code):
        return None
    return tracking_code


def _order_reference_from_conversation(
    conversation: SupportConversation,
) -> str | None:
    latest_bot_message = SupportMessage.query.filter(
        SupportMessage.conversation_id == conversation.id,
        SupportMessage.sender_type == "agent",
        SupportMessage.sender_admin_id.is_(None),
        SupportMessage.sender_name == "FityStores Assistant",
    ).order_by(SupportMessage.id.desc()).first()
    if not latest_bot_message:
        return None
    customer_messages = SupportMessage.query.filter(
        SupportMessage.conversation_id == conversation.id,
        SupportMessage.sender_type == "customer",
        SupportMessage.id < latest_bot_message.id,
    ).order_by(SupportMessage.id.desc()).all()
    for customer_message in customer_messages:
        reference = _parse_order_reference(customer_message.body)
        if reference:
            return reference
    return None


def _order_detail_reply(
    conversation: SupportConversation,
    step: str,
    body: str,
) -> tuple[str, list[dict[str, str]], bool]:
    if support_order_details_help_requested(body):
        return support_order_detail_guidance(step), [], False

    if step == "reference":
        if not _parse_order_reference(body):
            return (
                "That doesn’t look like an order reference. "
                + support_order_detail_prompt(step),
                [],
                False,
            )
        return support_order_detail_prompt("tracking_token"), [], False

    tracking_code = _parse_private_tracking_code(body)
    if not tracking_code:
        return (
            "I couldn’t read that as a Private Tracking Code. "
            + support_order_detail_prompt("tracking_token"),
            [],
            False,
        )

    reference = _order_reference_from_conversation(conversation)
    order = (
        Order.query.filter_by(reference=reference, tracking_token=tracking_code).first()
        if reference
        else None
    )
    if not order:
        return (
            "I couldn’t verify those details together. Please check both codes; let’s "
            "enter them again. "
            + support_order_detail_prompt("reference"),
            [],
            False,
        )

    return (
        f"{ORDER_DETAILS_SHARED_MARKER}\n"
        f"Order Reference: {order.reference}\n"
        f"Private Tracking Code: {order.tracking_token}\n"
        "I found your order. Its latest progress and item details are below.",
        support_order_confirmation_replies(),
        False,
    )


def _verified_order_details(message: SupportMessage) -> dict | None:
    if (
        message.sender_type != "agent"
        or message.sender_admin_id is not None
        or message.sender_name != "FityStores Assistant"
        or ORDER_DETAILS_SHARED_MARKER not in message.body
    ):
        return None
    reference = re.search(
        r"(?m)^Order Reference: ([A-Za-z0-9-]{1,24})$",
        message.body,
    )
    tracking_code = re.search(
        r"(?m)^Private Tracking Code: ([A-Za-z0-9_-]{1,96})$",
        message.body,
    )
    if not reference or not tracking_code:
        return None

    order = (
        Order.query.options(
            selectinload(Order.items)
            .joinedload(OrderItem.product)
            .selectinload(Product.images),
            selectinload(Order.history),
            selectinload(Order.payment_attempts),
        )
        .filter_by(
            reference=reference.group(1).upper(),
            tracking_token=tracking_code.group(1),
        )
        .first()
    )
    if not order:
        return None

    progress = [
        {
            "label": step["label"],
            "description": step["description"],
            "state": step["state"],
            "state_label": step["state_label"],
            "updated_at": (
                step["time"].isoformat()
                + ("Z" if step["time"].tzinfo is None else "")
                if step["time"]
                else None
            ),
        }
        for step in order_progress_steps(order)
    ]
    items = []
    for item in order.items:
        product = item.product
        image = product_display_image(product) if product else None
        description = (
            " ".join(
                unescape_html(re.sub(r"<[^>]*>", " ", product.description or "")).split()
            )[:320]
            if product
            else "Product description is not available."
        )
        items.append(
            {
                "name": item.product_name,
                "variant": item.variant_label or "",
                "quantity": item.quantity,
                "description": description or "Product description is not available.",
                "image_url": product_image_url(image),
                "image_alt": product_image_alt(
                    image,
                    fallback=f"{item.product_name} image",
                ),
            }
        )
    return {
        "reference": order.reference,
        "status": order.status,
        "payment_status": order.payment_status,
        "fulfilment_method": order.fulfilment_method,
        "progress": progress,
        "items": items,
    }


def _support_product_cards(message: SupportMessage) -> list[dict]:
    if (
        message.sender_type != "agent"
        or message.sender_admin_id is not None
        or message.sender_name != "FityStores Assistant"
    ):
        return []

    marker = "__fity_support_product_slug__"
    sample_url = url_for("public.product_detail", slug=marker)
    prefix, suffix = sample_url.split(marker, 1)
    product_url_pattern = re.compile(
        re.escape(prefix)
        + r"([A-Za-z0-9_-]+)"
        + re.escape(suffix)
        + r"(?=$|[\s/?#])"
    )
    slugs = list(dict.fromkeys(
        match.group(1) for match in product_url_pattern.finditer(message.body)
    ))
    if not slugs:
        return []

    products = (
        Product.query.options(
            selectinload(Product.images),
        )
        .filter(Product.active.is_(True), Product.slug.in_(slugs))
        .all()
    )
    products_by_slug = {product.slug: product for product in products}
    cards = []
    for slug in slugs:
        product = products_by_slug.get(slug)
        if not product:
            continue
        image = product_display_image(product)
        cards.append(
            {
                "name": product.name,
                "image_url": product_image_url(image),
                "image_alt": product_image_alt(
                    image,
                    fallback=f"{product.name} product image",
                ),
                "url": url_for("public.product_detail", slug=product.slug),
            }
        )
    return cards


def _assistant_action_payload(message: SupportMessage) -> dict:
    if (
        message.sender_type != "agent"
        or message.sender_admin_id is not None
        or message.sender_name != "FityStores Assistant"
    ):
        return {}

    payload = {}
    product_cards = _support_product_cards(message)
    if product_cards:
        payload["product_cards"] = product_cards
    body = message.body.lower()
    if (
        url_for("public.contact") in message.body
        or "connect you with customer care" in body
        or "whatsapp:" in body
    ):
        phone_number = clean_phone(LOCAL_CONTACT_NUMBER)
        if 7 <= len(phone_number) <= 15:
            payload["support_call_url"] = f"tel:+{phone_number}"
    return payload


def _customer_message_payload(message: SupportMessage) -> dict:
    payload = message_payload(message)
    order_details = _verified_order_details(message)
    if order_details:
        payload["order_details"] = order_details
    payload.update(_assistant_action_payload(message))
    return payload


@support_bp.get("/presence")
def customer_presence():
    now = datetime.utcnow()
    agents = SupportAgentPresence.query.filter(
        SupportAgentPresence.status == "available",
        SupportAgentPresence.heartbeat_at >= now - PRESENCE_FRESHNESS,
    ).count()
    return jsonify({"available": agents > 0, "available_agents": agents})


@support_bp.get("/conversations")
def customer_conversations():
    customer = current_customer()
    if not customer:
        return jsonify({"error": "Sign in with your FityStores account to use chat."}), 401
    query = SupportConversation.query.filter(SupportConversation.status != "closed")
    query = query.filter(
        SupportConversation.account_id == customer.id,
        SupportConversation.customer_first_name != "",
        SupportConversation.customer_last_name != "",
    )
    conversations = query.order_by(SupportConversation.last_message_at.desc()).limit(10).all()
    return jsonify({"conversations": [conversation_payload(item) for item in conversations]})


@support_bp.post("/conversations")
def create_conversation():
    if current_admin():
        abort(403)
    customer = current_customer()
    if not customer:
        return jsonify({"error": "Sign in with your FityStores account to use chat."}), 401
    payload = request.get_json(silent=True) or {}
    topic = str(payload.get("topic") or "general").strip().lower()
    if topic not in SUPPORT_TOPICS:
        return jsonify({"error": "Choose a valid support topic."}), 400
    first_name = _clean_chat_name(payload.get("first_name"))
    last_name = _clean_chat_name(payload.get("last_name"))
    body = str(payload.get("body") or "").strip()
    client_message_id = str(payload.get("client_message_id") or "").strip()
    if not first_name or not last_name:
        return jsonify({"error": "Enter your first and last name for this chat."}), 400
    if not body or len(body) > 2000:
        return jsonify({"error": "Your first message must contain 1–2000 characters."}), 400
    if not _valid_message_id(client_message_id):
        return jsonify({"error": "Invalid message identifier."}), 400
    if not allow_support_action(
        "support_conversation",
        _support_identity(),
        limit=5,
        window_minutes=15,
    ):
        return jsonify({"error": "Please wait before starting another support chat."}), 429

    try:
        conversation, created = _new_or_existing_conversation(
            topic, customer, first_name, last_name
        )
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_conversation_create_failed")
        return jsonify({"error": "Support chat is temporarily unavailable. Please try again."}), 503

    try:
        message, message_created = _store_message(
            conversation,
            body,
            client_message_id,
            sender_type="customer",
            sender_name=f"{first_name} {last_name}"[:100],
            sender_account_id=customer.id,
        )
        if not message:
            return jsonify({"error": "Message identifier was already used."}), 409
        if not message_created:
            previous_bot_message = _bot_message_for_trigger(
                conversation,
                client_message_id,
            )
            if previous_bot_message:
                is_waiting = (
                    conversation.status == "waiting"
                    and not conversation.escalation_requested_at
                )
                return jsonify(
                    {
                        "conversation": conversation_payload(conversation),
                        "message": message_payload(message),
                        "bot_message": _customer_message_payload(previous_bot_message),
                        "quick_replies": support_bot_retry_quick_replies(
                            conversation,
                            previous_bot_message.body,
                        ),
                        "connect_to_agent": (
                            is_waiting
                            and support_human_handover_requested(
                                body,
                                conversation=conversation,
                                current_message_id=message.id,
                            )
                        ),
                        "created": created,
                    }
                ), 200
        opening = support_bot_opening(
            topic,
            first_name,
            body,
            conversation=conversation,
            current_message_id=message.id,
        )
        if support_bot_should_close_conversation(body):
            conversation.status = "closed"
            conversation.updated_at = datetime.utcnow()
        bot_message, bot_created = _store_bot_message(
            conversation,
            opening["body"],
            client_message_id,
        )
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_initial_message_create_failed conversation_id=%s", conversation.id)
        return jsonify({"error": "Your message could not be saved. Please try again."}), 503

    if message_created:
        _emit_message(conversation, message)
    if bot_created:
        _emit_message(conversation, bot_message)
    _queue_support_notice(conversation, message)
    return jsonify(
        {
            "conversation": conversation_payload(conversation),
            "message": message_payload(message),
            "bot_message": _customer_message_payload(bot_message),
            "quick_replies": opening["quick_replies"],
            "connect_to_agent": (
                conversation.status == "waiting"
                and not conversation.escalation_requested_at
                and support_human_handover_requested(
                    body,
                    conversation=conversation,
                    current_message_id=message.id,
                )
            ),
            "created": created,
        }
    ), 201 if message_created else 200


@support_bp.get("/conversations/<public_id>/messages")
def customer_messages(public_id: str):
    conversation = _find_owned_conversation(public_id)
    try:
        after_id = max(0, int(request.args.get("after", "0")))
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid message cursor."}), 400
    messages = SupportMessage.query.filter(
        SupportMessage.conversation_id == conversation.id,
        SupportMessage.id > after_id,
    ).options(selectinload(SupportMessage.attachment)).order_by(
        SupportMessage.id
    ).limit(100).all()
    return jsonify(
        {
            "conversation": conversation_payload(conversation),
            "messages": [_customer_message_payload(item) for item in messages],
        }
    )


@support_bp.post("/conversations/<public_id>/reassurance")
def customer_waiting_reassurance(public_id: str):
    conversation = SupportConversation.query.with_for_update().filter_by(
        public_id=public_id
    ).first()
    if not conversation or not owns_conversation(conversation):
        abort(404)

    if conversation.status == "closed" or not conversation.escalation_requested_at:
        return jsonify({"active": False, "agent_responded": False, "message": None})

    try:
        agent_response = SupportMessage.query.filter(
            SupportMessage.conversation_id == conversation.id,
            SupportMessage.sender_type == "agent",
            SupportMessage.sender_admin_id.is_not(None),
        ).first()
        if agent_response:
            return jsonify({"active": False, "agent_responded": True, "message": None})

        latest_customer_message = SupportMessage.query.filter(
            SupportMessage.conversation_id == conversation.id,
            SupportMessage.sender_type == "customer",
            SupportMessage.created_at >= conversation.escalation_requested_at,
        ).order_by(
            SupportMessage.id.desc()
        ).first()
        waiting_since = (
            latest_customer_message.created_at
            if latest_customer_message
            else conversation.escalation_requested_at
        )
        interval_index = int(
            (datetime.utcnow() - waiting_since).total_seconds()
            // _SUPPORT_WAIT_INTERVAL.total_seconds()
        )
        if interval_index < 1:
            return jsonify({"active": True, "agent_responded": False, "message": None})

        waiting_message = _SUPPORT_WAIT_MESSAGES[
            (interval_index - 1) % len(_SUPPORT_WAIT_MESSAGES)
        ]
        customer_name = support_conversation_customer_name(conversation)
        if customer_name and "! " in waiting_message:
            opening, remainder = waiting_message.split("! ", 1)
            remainder = remainder[0].lower() + remainder[1:]
            waiting_message = f"{opening}! {customer_name}, {remainder}"
        namespace = uuid5(NAMESPACE_URL, str(current_app.secret_key))
        client_message_id = str(uuid5(
            namespace,
            (
                f"support-wait-reassurance:{conversation.public_id}:"
                f"{latest_customer_message.id if latest_customer_message else 0}:"
                f"{interval_index}"
            ),
        ))
        message, created = _store_message(
            conversation,
            waiting_message,
            client_message_id,
            sender_type="agent",
            sender_name="FityStores Assistant",
        )
        if not message:
            logger.error(
                "support_wait_reassurance_id_conflict conversation_id=%s",
                conversation.id,
            )
            return jsonify({"error": "A waiting update could not be saved."}), 503
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_wait_reassurance_failed conversation_id=%s", conversation.id)
        return jsonify({"error": "A waiting update could not be saved."}), 503

    if created:
        _emit_message(conversation, message)
    return jsonify(
        {
            "active": True,
            "agent_responded": False,
            "message": message_payload(message),
        }
    )


@support_bp.get("/conversations/<public_id>/transcript")
def customer_transcript(public_id: str):
    conversation = _find_owned_conversation(public_id)
    return _support_transcript_response(conversation)


def _support_transcript_response(conversation: SupportConversation):
    messages = SupportMessage.query.filter_by(
        conversation_id=conversation.id
    ).options(selectinload(SupportMessage.attachment)).order_by(
        SupportMessage.id
    ).all()
    lines = [f"FityStores support chat - {SUPPORT_TOPICS[conversation.topic]}", ""]
    for message in messages:
        timestamp = message.created_at.strftime("%Y-%m-%d %H:%M UTC")
        lines.extend((f"[{timestamp}] {message.sender_name}", message.body))
        if message.attachment:
            lines.append(f"Attachment: {message.attachment.filename}")
        lines.append("")
    response = Response("\n".join(lines), mimetype="text/plain")
    response.headers["Content-Disposition"] = (
        f'attachment; filename="fitystores-chat-{conversation.public_id}.txt"'
    )
    return response


def _authorized_support_attachment(public_id: str, attachment_id: int) -> SupportAttachment:
    attachment = SupportAttachment.query.join(SupportMessage).join(
        SupportConversation
    ).filter(
        SupportAttachment.id == attachment_id,
        SupportConversation.public_id == public_id,
    ).first_or_404()
    conversation = attachment.message.conversation
    admin = current_admin()
    if not (
        can_access_support_conversation(admin, conversation)
        if admin
        else owns_conversation(conversation)
    ):
        abort(404)
    return attachment


@support_bp.get("/conversations/<public_id>/attachments/<int:attachment_id>")
def download_attachment(public_id: str, attachment_id: int):
    attachment = _authorized_support_attachment(public_id, attachment_id)
    return send_file(
        BytesIO(attachment.data),
        mimetype="application/octet-stream",
        as_attachment=True,
        download_name=attachment.filename,
        max_age=0,
    )


@support_bp.get("/conversations/<public_id>/attachments/<int:attachment_id>/document-preview")
def preview_document_attachment(public_id: str, attachment_id: int):
    attachment = _authorized_support_attachment(public_id, attachment_id)
    if attachment.content_type not in {"application/pdf", "text/plain", "text/csv"}:
        abort(404)
    response = send_file(
        BytesIO(attachment.data),
        mimetype=attachment.content_type,
        as_attachment=False,
        download_name=attachment.filename,
        max_age=0,
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "private, max-age=300"
    return response


def _optimized_support_image_preview(attachment: SupportAttachment) -> bytes:
    with Image.open(BytesIO(attachment.data)) as source:
        image = ImageOps.exif_transpose(source)
        image.thumbnail(_SUPPORT_IMAGE_PREVIEW_SIZE, Image.Resampling.LANCZOS)
        output = BytesIO()
        if attachment.content_type == "image/jpeg":
            if image.mode not in {"L", "RGB"}:
                image = image.convert("RGB")
            image.save(output, format="JPEG", quality=76, optimize=True, progressive=True)
        elif attachment.content_type == "image/png":
            if image.mode not in {"L", "RGB", "RGBA"}:
                image = image.convert("RGBA" if "transparency" in image.info else "RGB")
            image.save(output, format="WEBP", quality=76, method=4)
        else:
            if image.mode not in {"L", "RGB", "RGBA"}:
                image = image.convert("RGBA" if "transparency" in image.info else "RGB")
            image.save(output, format="WEBP", quality=76, method=4)
        return output.getvalue()


@support_bp.get("/conversations/<public_id>/attachments/<int:attachment_id>/preview")
def preview_attachment(public_id: str, attachment_id: int):
    attachment = _authorized_support_attachment(public_id, attachment_id)
    if attachment.content_type not in _SUPPORT_IMAGE_FORMATS:
        abort(404)
    try:
        image_data = _optimized_support_image_preview(attachment)
    except (
        Image.DecompressionBombError,
        UnidentifiedImageError,
        OSError,
        ValueError,
    ):
        logger.exception("support_image_preview_failed attachment_id=%s", attachment.id)
        abort(404)
    response = send_file(
        BytesIO(image_data),
        mimetype=(
            "image/webp"
            if attachment.content_type == "image/png"
            else attachment.content_type
        ),
        as_attachment=False,
        download_name=attachment.filename,
        max_age=0,
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "private, max-age=3600"
    return response


@support_bp.post("/conversations/<public_id>/messages")
def customer_send_message(public_id: str):
    if not current_customer():
        return jsonify({"error": "Sign in with your FityStores account to use chat."}), 401
    conversation = _find_owned_conversation(public_id)
    (
        body,
        client_message_id,
        attachment,
        attachment_error,
        selected_faq_id,
    ) = _message_request_data()
    if attachment_error:
        return jsonify({"error": attachment_error}), 400
    if not body or len(body) > 2000:
        return jsonify({"error": "Messages must contain 1–2000 characters."}), 400
    if not _valid_message_id(client_message_id):
        return jsonify({"error": "Invalid message identifier."}), 400
    customer = current_customer()
    sender_name = (
        f"{conversation.customer_first_name} {conversation.customer_last_name}".strip()
    )
    if not sender_name:
        return jsonify({"error": "Add your chat name before sending a message."}), 409
    identity = f"customer:{customer.id}"
    existing = SupportMessage.query.filter_by(
        conversation_id=conversation.id,
        client_message_id=client_message_id,
    ).first()
    if existing:
        if (
            existing.sender_type != "customer"
            or existing.body != body
            or not _attachment_matches(existing, attachment)
        ):
            return jsonify({"error": "Message identifier was already used."}), 409
        message = existing
        created = False
        previous_bot_message = _bot_message_for_trigger(conversation, client_message_id)
        if previous_bot_message and (
            support_order_detail_step(previous_bot_message.body)
            or any(
                marker in previous_bot_message.body
                for marker in (
                    ORDER_DETAILS_SHARED_MARKER,
                    ORDER_CONFIRMATION_PROMPT_MARKER,
                    ORDER_CONFIRMATION_ACCEPTED_MARKER,
                    ORDER_SATISFACTION_PROMPT_MARKER,
                    ORDER_SUPPORT_HANDOFF_MARKER,
                    ORDER_SATISFIED_MARKER,
                )
            )
        ):
            previous_body = previous_bot_message.body
            is_waiting = (
                conversation.status == "waiting"
                and not conversation.escalation_requested_at
            )
            if (
                ORDER_DETAILS_SHARED_MARKER in previous_body
                or ORDER_CONFIRMATION_PROMPT_MARKER in previous_body
            ):
                retry_replies = support_order_confirmation_replies() if is_waiting else []
            elif (
                ORDER_CONFIRMATION_ACCEPTED_MARKER in previous_body
                or ORDER_SATISFACTION_PROMPT_MARKER in previous_body
            ):
                retry_replies = support_order_details_replies() if is_waiting else []
            elif ORDER_SUPPORT_HANDOFF_MARKER in previous_body:
                retry_replies = support_order_handoff_replies() if is_waiting else []
            else:
                retry_replies = []
            return jsonify(
                {
                    "message": message_payload(message),
                    "bot_message": _customer_message_payload(previous_bot_message),
                    "quick_replies": retry_replies,
                    "connect_to_agent": (
                        ORDER_SUPPORT_HANDOFF_MARKER in previous_body and is_waiting
                    ),
                    "conversation": (
                        conversation_payload(conversation)
                        if ORDER_SATISFIED_MARKER in previous_body
                        else None
                    ),
                }
            ), 200
        if previous_bot_message:
            is_waiting = (
                conversation.status == "waiting"
                and not conversation.escalation_requested_at
            )
            return jsonify(
                {
                    "message": message_payload(message),
                    "bot_message": _customer_message_payload(previous_bot_message),
                    "quick_replies": support_bot_retry_quick_replies(
                        conversation,
                        previous_bot_message.body,
                    ),
                    "connect_to_agent": (
                        is_waiting
                        and support_human_handover_requested(
                            body,
                            conversation=conversation,
                            current_message_id=message.id,
                        )
                    ),
                    "conversation": (
                        conversation_payload(conversation)
                        if (
                            conversation.status == "closed"
                            or support_human_handover_cancel_requested(body)
                        )
                        else None
                    ),
                }
            ), 200
        if conversation.status == "closed":
            return jsonify({"error": "This conversation is closed. Start a new chat for more help."}), 409
    else:
        if conversation.status == "closed":
            return jsonify({"error": "This conversation is closed. Start a new chat for more help."}), 409
        if not allow_support_action("support_message", identity, limit=20, window_minutes=5):
            return jsonify({"error": "You are sending messages too quickly. Please wait a moment."}), 429
        try:
            message, created = _store_message(
                conversation,
                body,
                client_message_id,
                sender_type="customer",
                sender_name=sender_name,
                sender_account_id=customer.id if customer else None,
                attachment=attachment,
            )
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception("support_message_create_failed conversation_id=%s", conversation.id)
            return jsonify({"error": "Your message could not be saved. Please try again."}), 503
        if not message:
            return jsonify({"error": "Message identifier was already used."}), 409

    if created:
        _emit_message(conversation, message)
    bot_message = None
    quick_replies = []
    connect_to_agent = False
    close_conversation = False
    handover_interruption_handled = False
    if (
        conversation.status == "waiting"
        and conversation.escalation_requested_at
        and not attachment
    ):
        customer_name = support_conversation_customer_name(conversation)
        if support_human_handover_cancel_requested(body):
            now = datetime.utcnow()
            cancellation = db.session.execute(
                update(SupportConversation)
                .where(
                    SupportConversation.id == conversation.id,
                    SupportConversation.status == "waiting",
                    SupportConversation.assigned_admin_id.is_(None),
                    SupportConversation.escalation_requested_at.is_not(None),
                )
                .values(escalation_requested_at=None, updated_at=now)
            )
            if cancellation.rowcount:
                name_part = f", {customer_name}" if customer_name else ""
                answer = (
                    f"Thanks for letting me know{name_part}. I’m glad I could help. "
                    "I won’t connect you to an agent. I’m here if you need anything else."
                )
                conversation.escalation_requested_at = None
                conversation.updated_at = now
                handover_interruption_handled = True
            else:
                db.session.refresh(conversation)
        elif support_waiting_frustration_requested(body):
            name_prefix = f"{customer_name}, " if customer_name else ""
            answer = (
                f"{name_prefix}I’m sorry the wait is taking so long. I understand "
                "it’s frustrating. Your request is still in the customer-care queue, "
                "and someone will join as soon as they’re available. Thank you for "
                "your patience."
            )
            handover_interruption_handled = True

        if handover_interruption_handled:
            try:
                bot_message, bot_created = _store_bot_message(
                    conversation,
                    answer,
                    client_message_id,
                )
            except SQLAlchemyError:
                db.session.rollback()
                logger.exception(
                    "support_bot_reply_create_failed conversation_id=%s",
                    conversation.id,
                )
                return jsonify(
                    {
                        "error": (
                            "Your message was saved, but the FityStores assistant "
                            "could not reply."
                        )
                    }
                ), 503
            if bot_created:
                _emit_message(conversation, bot_message)

    if (
        conversation.status == "waiting"
        and not conversation.escalation_requested_at
        and not handover_interruption_handled
    ):
        try:
            order_detail_step = _latest_order_detail_step(conversation)
            order_followup_stage = (
                _latest_order_followup_stage(conversation)
                if not order_detail_step
                else None
            )
            if selected_faq_id is not None and not attachment:
                answer, quick_replies = answer_support_question(
                    conversation.topic,
                    body,
                    conversation=conversation,
                    current_message_id=message.id,
                    selected_faq_id=selected_faq_id,
                )
            elif support_human_handover_requested(
                body,
                conversation=conversation,
                current_message_id=message.id,
            ) and not attachment:
                answer, quick_replies = answer_support_question(
                    conversation.topic,
                    body,
                    conversation=conversation,
                    current_message_id=message.id,
                )
                connect_to_agent = True
            elif support_bot_context_reset_requested(body) and not attachment:
                answer, quick_replies = answer_support_question(
                    conversation.topic,
                    body,
                    conversation=conversation,
                    current_message_id=message.id,
                )
            elif support_bot_should_close_conversation(body) and not attachment:
                answer, quick_replies = answer_support_question(
                    conversation.topic,
                    body,
                    conversation=conversation,
                    current_message_id=message.id,
                )
                close_conversation = True
            elif order_detail_step and attachment:
                answer = (
                    "I’ve received your file. To continue with your order, "
                    + support_order_detail_prompt(order_detail_step)
                )
            elif order_detail_step:
                answer, quick_replies, connect_to_agent = _order_detail_reply(
                    conversation,
                    order_detail_step,
                    body,
                )
            elif order_followup_stage == "confirmation":
                answer, quick_replies, connect_to_agent = _order_confirmation_reply(body)
            elif order_followup_stage == "satisfaction":
                (
                    answer,
                    quick_replies,
                    connect_to_agent,
                    close_conversation,
                ) = _order_satisfaction_reply(body)
            else:
                answer, quick_replies = answer_support_question(
                    conversation.topic,
                    body,
                    conversation=conversation,
                    current_message_id=message.id,
                )
                connect_to_agent = support_human_handover_requested(
                    body,
                    conversation=conversation,
                    current_message_id=message.id,
                )
            if close_conversation:
                conversation.status = "closed"
                conversation.updated_at = datetime.utcnow()
            if attachment and not order_detail_step and not order_followup_stage:
                answer = (
                    "I’ve received your file. If you need a staff member to review it, "
                    "choose “Connect me to customer care” when you’re ready."
                )
            bot_message, bot_created = _store_bot_message(
                conversation,
                answer,
                client_message_id,
            )
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception("support_bot_reply_create_failed conversation_id=%s", conversation.id)
            return jsonify(
                {
                    "error": "Your message was saved, but the FityStores assistant could not reply."
                }
            ), 503
        if bot_created:
            _emit_message(conversation, bot_message)
        if close_conversation:
            socketio.emit(
                "closed",
                {"conversation": conversation_payload(conversation)},
                to=conversation_room(conversation),
                namespace="/support",
            )
    return jsonify(
        {
            "message": message_payload(message),
            "bot_message": _customer_message_payload(bot_message) if bot_message else None,
            "quick_replies": quick_replies,
            "connect_to_agent": connect_to_agent,
            "conversation": (
                conversation_payload(conversation)
                if close_conversation or handover_interruption_handled
                else None
            ),
        }
    ), 201 if created else 200


@support_bp.post("/conversations/<public_id>/escalate")
def customer_request_agent(public_id: str):
    customer = current_customer()
    if not customer:
        return jsonify({"error": "Sign in with your FityStores account to use chat."}), 401
    conversation = _find_owned_conversation(public_id)
    payload = request.get_json(silent=True) or {}
    prior_message_id = payload.get("prior_customer_message_id")
    prior_customer_message = None
    if prior_message_id is not None:
        if not isinstance(prior_message_id, str) or not _valid_message_id(prior_message_id):
            return jsonify({"error": "Invalid customer message identifier."}), 400
        prior_customer_message = SupportMessage.query.filter_by(
            conversation_id=conversation.id,
            client_message_id=prior_message_id,
            sender_type="customer",
            sender_account_id=customer.id,
        ).first()
        prior_bot_message = _bot_message_for_trigger(conversation, prior_message_id)
        order_handoff = bool(
            prior_customer_message
            and _order_decision(prior_customer_message.body) is False
            and prior_bot_message
            and ORDER_SUPPORT_HANDOFF_MARKER in prior_bot_message.body
        )
        explicit_handoff = bool(
            prior_customer_message
            and prior_bot_message
            and support_bot_handover_offered(prior_bot_message.body)
        )
        if not prior_customer_message or not (order_handoff or explicit_handoff):
            return jsonify({"error": "The customer-care request could not be verified."}), 409
    if conversation.status == "closed":
        return jsonify({"error": "This conversation is closed."}), 409
    if conversation.status == "assigned":
        return jsonify(
            {
                "conversation": conversation_payload(conversation),
                "customer_message": None,
                "bot_message": None,
            }
        ), 200

    if not allow_support_action(
        "support_escalation",
        f"customer:{customer.id}",
        limit=5,
        window_minutes=15,
    ):
        return jsonify({"error": "Please wait before requesting customer care again."}), 429

    request_id = str(uuid5(
        uuid5(NAMESPACE_URL, str(current_app.secret_key)),
        f"support-escalation-request:{conversation.public_id}",
    ))
    try:
        conversation.escalation_requested_at = (
            conversation.escalation_requested_at or datetime.utcnow()
        )
        db.session.commit()
        if prior_customer_message:
            customer_message, customer_created = prior_customer_message, False
        else:
            customer_message, customer_created = _store_message(
                conversation,
                "Please connect me with customer care.",
                request_id,
                sender_type="customer",
                sender_name=(
                    f"{conversation.customer_first_name} {conversation.customer_last_name}".strip()
                ),
                sender_account_id=customer.id,
            )
        customer_name = support_conversation_customer_name(conversation)
        queue_message = (
            f"You’re in the customer care queue, {customer_name}. "
            "Our agents are helping other customers and will join this chat as soon "
            "as someone is available."
            if customer_name
            else (
                "You’re in the customer care queue. Our agents are helping other "
                "customers and will join this chat as soon as someone is available."
            )
        )
        bot_message, bot_created = _store_bot_message(
            conversation,
            queue_message,
            request_id,
        )
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_escalation_request_failed conversation_id=%s", conversation.id)
        return jsonify({"error": "Customer care could not be contacted. Please try again."}), 503
    if customer_created:
        _emit_message(conversation, customer_message)
    if bot_created:
        _emit_message(conversation, bot_message)
    socketio.emit(
        "queue_update",
        {"conversation_id": conversation.public_id, "status": conversation.status},
        to="support-agents",
        namespace="/support",
    )
    try:
        dispatched = _dispatch_waiting_conversations(datetime.utcnow())
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_queue_dispatch_failed conversation_id=%s", conversation.id)
        dispatched = []
    for assigned_conversation in dispatched:
        _emit_assigned_conversation(assigned_conversation)
    if dispatched:
        _broadcast_agent_presence(datetime.utcnow())
    return jsonify(
        {
            "conversation": conversation_payload(conversation),
            "customer_message": message_payload(customer_message),
            "bot_message": _customer_message_payload(bot_message),
        }
    ), 200 if not customer_created else 201


@support_bp.post("/conversations/<public_id>/resolve")
def customer_resolve_conversation(public_id: str):
    customer = current_customer()
    if not customer:
        return jsonify({"error": "Sign in with your FityStores account to use chat."}), 401
    conversation = _find_owned_conversation(public_id)
    if conversation.status != "waiting" or conversation.escalation_requested_at:
        return jsonify({"error": "This conversation can no longer be resolved by the assistant."}), 409
    if not allow_support_action(
        "support_resolution",
        f"customer:{customer.id}",
        limit=10,
        window_minutes=15,
    ):
        return jsonify({"error": "Please wait before resolving another support chat."}), 429

    resolution_id = str(uuid5(
        uuid5(NAMESPACE_URL, str(current_app.secret_key)),
        f"support-resolved:{conversation.public_id}",
    ))
    try:
        customer_message, customer_created = _store_message(
            conversation,
            "That answered my question.",
            resolution_id,
            sender_type="customer",
            sender_name=(
                f"{conversation.customer_first_name} {conversation.customer_last_name}".strip()
            ),
            sender_account_id=customer.id,
        )
        bot_message, bot_created = _store_bot_message(
            conversation,
            "Glad I could help. Please rate your support experience below when you have a moment. "
            "You can start another chat any time you need us.",
            resolution_id,
        )
        conversation.status = "closed"
        conversation.updated_at = datetime.utcnow()
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_conversation_resolve_failed conversation_id=%s", conversation.id)
        return jsonify({"error": "Your support chat could not be closed. Please try again."}), 503
    if customer_created:
        _emit_message(conversation, customer_message)
    if bot_created:
        _emit_message(conversation, bot_message)
    socketio.emit(
        "closed",
        {"conversation": conversation_payload(conversation)},
        to=conversation_room(conversation),
        namespace="/support",
    )
    return jsonify(
        {
            "conversation": conversation_payload(conversation),
            "customer_message": message_payload(customer_message),
            "bot_message": _customer_message_payload(bot_message),
        }
    ), 200 if not customer_created else 201


@support_bp.post("/conversations/<public_id>/leave")
def customer_leave_conversation(public_id: str):
    customer = current_customer()
    if not customer:
        return jsonify({"error": "Sign in with your FityStores account to use chat."}), 401
    conversation = _find_owned_conversation(public_id)
    if conversation.status != "closed":
        conversation.status = "closed"
        conversation.updated_at = datetime.utcnow()
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception(
                "support_conversation_leave_failed conversation_id=%s",
                conversation.id,
            )
            return jsonify({"error": "Your support chat could not be closed. Please try again."}), 503

        payload = conversation_payload(conversation)
        socketio.emit(
            "closed",
            {"conversation": payload},
            to=conversation_room(conversation),
            namespace="/support",
        )
        socketio.emit(
            "queue_update",
            {"conversation_id": conversation.public_id, "status": "closed"},
            to="support-agents",
            namespace="/support",
        )
    return jsonify({"conversation": conversation_payload(conversation)})


@support_bp.post("/conversations/<public_id>/rating")
def customer_rate_conversation(public_id: str):
    if not current_customer():
        return jsonify({"error": "Sign in with your FityStores account to rate support."}), 401
    conversation = SupportConversation.query.with_for_update().filter_by(
        public_id=public_id
    ).first()
    if not conversation or not owns_conversation(conversation):
        abort(404)
    if conversation.status != "closed":
        return jsonify({"error": "You can rate this conversation after it is closed."}), 409
    payload = request.get_json(silent=True) or {}
    rating = payload.get("rating")
    if isinstance(rating, bool) or not isinstance(rating, int) or not 1 <= rating <= 5:
        return jsonify({"error": "Choose a rating from 1 to 5."}), 400
    comment = " ".join(str(payload.get("comment") or "").split())[:1000]
    if conversation.customer_rated_at:
        return jsonify({"error": "This conversation has already been rated."}), 409
    conversation.customer_rating = rating
    conversation.customer_rating_comment = comment
    conversation.customer_rated_at = datetime.utcnow()
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_conversation_rating_failed conversation_id=%s", conversation.id)
        return jsonify({"error": "Your rating could not be saved. Please try again."}), 503
    return jsonify({"rating": conversation.customer_rating}), 201


def _require_support_admin():
    admin = current_admin()
    if (
        not admin
        or admin.role not in {"owner", "admin", "support_agent"}
        or (admin.role == "support_agent" and admin.support_knowledge_only)
    ):
        abort(403)
    return admin


def _require_support_manager():
    admin = current_admin()
    is_knowledge_trainer = bool(
        admin
        and admin.role == "support_agent"
        and admin.support_knowledge_only
    )
    if not is_knowledge_trainer:
        admin = _require_support_admin()
        if admin.role not in {"owner", "admin"}:
            abort(403)
    if not admin:
        abort(403)
    inspector = inspect(db.engine)
    required_tables = {
        "support_bot_knowledge_relationship",
        "support_bot_faq_embedding",
        "support_bot_configuration",
        "support_bot_interaction",
        "support_bot_message_feedback",
        "support_bot_faq_variation",
        "support_bot_knowledge_audit",
    }
    required_columns = {
        "support_bot_faq": {
            "title", "description", "language", "priority", "status",
            "review_date", "created_by_admin_id", "approved_by_admin_id",
            "approved_at",
        },
        "support_bot_interaction": {"resolved_faq_id"},
        "support_bot_unknown_question": {
            "admin_notes", "merged_into_id", "linked_faq_id"
        },
    }
    if not required_tables.issubset(set(inspector.get_table_names())):
        abort(
            503,
            description=(
                "Support bot intelligence schema is not installed. Run the "
                "backup-confirmed support bot migration before using this page."
            ),
        )
    for table_name, columns in required_columns.items():
        if not inspector.has_table(table_name) or not columns.issubset(
            {column["name"] for column in inspector.get_columns(table_name)}
        ):
            abort(
                503,
                description=(
                    "Support bot intelligence schema is incomplete. Run the "
                    "backup-confirmed support bot migration before using this page."
                ),
            )
    return admin


def _require_support_knowledge_admin():
    admin = _require_support_manager()
    if admin.role not in {"owner", "admin"}:
        abort(403)
    return admin


def _set_agent_presence(admin: AdminUser, status: str, now: datetime) -> SupportAgentPresence:
    presence = db.session.get(SupportAgentPresence, admin.id)
    if not presence:
        presence = SupportAgentPresence(admin_id=admin.id, status=status)
        db.session.add(presence)
    presence.status = status
    presence.heartbeat_at = now
    return presence


def _claim_next_waiting_conversation(admin: AdminUser, now: datetime):
    if admin.role != "support_agent":
        return None
    presence = SupportAgentPresence.query.filter_by(admin_id=admin.id).with_for_update().first()
    if not presence or presence.status != "available" or not presence_is_fresh(presence.heartbeat_at, now=now):
        return None
    active_count = SupportConversation.query.filter_by(
        assigned_admin_id=admin.id,
        status="assigned",
    ).count()
    if active_count:
        presence.status = "busy"
        presence.heartbeat_at = now
        return None

    waiting = SupportConversation.query.filter(
        SupportConversation.status == "waiting",
        SupportConversation.escalation_requested_at.is_not(None),
        SupportConversation.assigned_admin_id.is_(None),
    ).order_by(
        SupportConversation.escalation_requested_at.asc(),
        SupportConversation.id.asc(),
    ).limit(25).all()
    for candidate in waiting:
        result = db.session.execute(
            update(SupportConversation)
            .where(
                SupportConversation.id == candidate.id,
                SupportConversation.status == "waiting",
                SupportConversation.assigned_admin_id.is_(None),
                SupportConversation.escalation_requested_at.is_not(None),
            )
            .values(
                status="assigned",
                assigned_admin_id=admin.id,
                updated_at=now,
            )
        )
        if result.rowcount == 1:
            presence.status = "busy"
            presence.heartbeat_at = now
            return SupportConversation.query.populate_existing().filter_by(
                id=candidate.id
            ).first()
    return None


def _release_stale_agent_conversations(now: datetime) -> None:
    stale_agents = SupportAgentPresence.query.join(
        AdminUser,
        AdminUser.id == SupportAgentPresence.admin_id,
    ).filter(
        AdminUser.role == "support_agent",
        AdminUser.support_knowledge_only.is_(False),
        SupportAgentPresence.status.in_(("available", "busy")),
        SupportAgentPresence.heartbeat_at < now - PRESENCE_FRESHNESS,
    ).all()
    for presence in stale_agents:
        presence.status = "away"
        for conversation in SupportConversation.query.filter_by(
            assigned_admin_id=presence.admin_id,
            status="assigned",
        ).all():
            conversation.assigned_admin_id = None
            conversation.status = "waiting"
            conversation.updated_at = now


def _dispatch_waiting_conversations(now: datetime) -> list[SupportConversation]:
    _release_stale_agent_conversations(now)
    available_agents = SupportAgentPresence.query.join(
        AdminUser,
        AdminUser.id == SupportAgentPresence.admin_id,
    ).filter(
        AdminUser.role == "support_agent",
        AdminUser.support_knowledge_only.is_(False),
        AdminUser.active.is_(True),
        SupportAgentPresence.status == "available",
        SupportAgentPresence.heartbeat_at >= now - PRESENCE_FRESHNESS,
    ).order_by(
        SupportAgentPresence.heartbeat_at.asc(),
        SupportAgentPresence.admin_id.asc(),
    ).all()
    assigned = []
    for presence in available_agents:
        agent = db.session.get(AdminUser, presence.admin_id)
        if agent:
            conversation = _claim_next_waiting_conversation(agent, now)
            if conversation:
                assigned.append(conversation)
    return assigned


def _emit_assigned_conversation(conversation: SupportConversation) -> None:
    payload = conversation_payload(conversation)
    socketio.emit(
        "assigned",
        {"conversation": payload},
        to=conversation_room(conversation),
        namespace="/support",
    )
    socketio.emit(
        "queue_update",
        {"conversation_id": conversation.public_id, "status": "assigned"},
        to="support-agents",
        namespace="/support",
    )


def _broadcast_agent_presence(now: datetime) -> None:
    available = SupportAgentPresence.query.filter(
        SupportAgentPresence.status == "available",
        SupportAgentPresence.heartbeat_at >= now - PRESENCE_FRESHNESS,
    ).count()
    socketio.emit(
        "presence",
        {"available": available > 0},
        namespace="/support",
    )


@support_admin_bp.get("/")
def dashboard():
    admin = current_admin()
    if not admin:
        return redirect(
            url_for("support_agents.agent_login", next=request.full_path)
        )
    if admin.support_knowledge_only:
        return redirect(url_for("support_admin.knowledge"))
    availability_status = "away"
    initial_conversation = None
    dispatched = []
    if admin.role == "support_agent":
        now = datetime.utcnow()
        try:
            active_count = SupportConversation.query.filter_by(
                assigned_admin_id=admin.id,
                status="assigned",
            ).count()
            availability_status = "busy" if active_count else "available"
            _set_agent_presence(admin, availability_status, now)
            if availability_status == "available":
                dispatched = _dispatch_waiting_conversations(now)
                initial_conversation = next(
                    (
                        conversation for conversation in dispatched
                        if conversation.assigned_admin_id == admin.id
                    ),
                    None,
                )
                if initial_conversation:
                    availability_status = "busy"
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception("support_agent_dashboard_presence_failed admin_id=%s", admin.id)
            abort(503)
        _broadcast_agent_presence(now)
        for conversation in dispatched:
            _emit_assigned_conversation(conversation)
        if initial_conversation:
            return redirect(url_for(
                "support_admin.dashboard",
                conversation=initial_conversation.public_id,
            ))
    return render_template(
        "admin/support_dashboard.html",
        title="Support inbox",
        availability_status=availability_status,
    )


def _render_support_knowledge(faq_import_report=None):
    admin = current_admin()
    is_knowledge_trainer = bool(admin and admin.support_knowledge_only)
    can_manage_trainers = bool(
        admin
        and (
            admin.role == "owner"
            or (admin.role == "admin" and admin.can_manage_support_agents)
        )
    )
    now = datetime.utcnow()
    since = now - timedelta(days=30)
    recent_interactions = SupportBotInteraction.query.filter(
        SupportBotInteraction.created_at >= since
    )
    trend_start = now.date() - timedelta(days=29)
    interaction_day = func.date(SupportBotInteraction.created_at)
    daily_interactions = recent_interactions.with_entities(
        interaction_day.label("day"),
        func.count(SupportBotInteraction.id).label("interactions"),
        func.sum(case(
            (SupportBotInteraction.response_source == "fallback", 1),
            else_=0,
        )).label("fallbacks"),
        func.sum(case(
            (SupportBotInteraction.response_source == "approved_knowledge", 1),
            else_=0,
        )).label("knowledge_replies"),
        func.avg(SupportBotInteraction.latency_ms).label("average_latency_ms"),
    ).group_by(interaction_day).order_by(interaction_day).all()
    daily_totals = {}
    for row in daily_interactions:
        day_key = row.day.isoformat() if hasattr(row.day, "isoformat") else str(row.day)
        daily_totals[day_key] = {
            "interactions": int(row.interactions or 0),
            "fallbacks": int(row.fallbacks or 0),
            "knowledge_replies": int(row.knowledge_replies or 0),
            "average_latency_ms": (
                round(float(row.average_latency_ms))
                if row.average_latency_ms is not None
                else None
            ),
        }

    trend_values = []
    for offset in range(30):
        day = trend_start + timedelta(days=offset)
        totals = daily_totals.get(day.isoformat(), {})
        trend_values.append({
            "date": day.isoformat(),
            "interactions": totals.get("interactions", 0),
            "fallbacks": totals.get("fallbacks", 0),
            "knowledge_replies": totals.get("knowledge_replies", 0),
            "average_latency_ms": totals.get("average_latency_ms"),
        })

    def chart_path(key, maximum):
        maximum = max(maximum, 1)
        last_index = max(len(trend_values) - 1, 1)
        segments = []
        current_segment = []
        for index, trend in enumerate(trend_values):
            value = trend[key]
            if value is None:
                if current_segment:
                    segments.append(current_segment)
                    current_segment = []
                continue
            current_segment.append((
                20 + index * 560 / last_index,
                154 - value * 124 / maximum,
            ))
        if current_segment:
            segments.append(current_segment)

        paths = []
        for segment in segments:
            if len(segment) == 1:
                x, y = segment[0]
                paths.append(f"M{x - 1:.1f} {y:.1f} L{x + 1:.1f} {y:.1f}")
            else:
                points = " L".join(f"{x:.1f} {y:.1f}" for x, y in segment)
                paths.append(f"M{points}")
        return " ".join(paths)

    max_interactions = max(
        (trend["interactions"] for trend in trend_values),
        default=0,
    )
    max_latency = max(
        (
            trend["average_latency_ms"]
            for trend in trend_values
            if trend["average_latency_ms"] is not None
        ),
        default=0,
    )
    bot_trends = {
        "interaction_path": chart_path("interactions", max_interactions),
        "fallback_path": chart_path("fallbacks", max_interactions),
        "knowledge_path": chart_path("knowledge_replies", max_interactions),
        "latency_path": chart_path("average_latency_ms", max_latency),
    }
    configuration = safe_configuration()
    average_latency = recent_interactions.with_entities(
        func.avg(SupportBotInteraction.latency_ms)
    ).scalar()
    trainers = []
    trainer_invitations = []
    if can_manage_trainers:
        trainers = AdminUser.query.filter(
            AdminUser.role == "support_agent",
            AdminUser.support_knowledge_only.is_(True),
            AdminUser.deleted_at.is_(None),
            AdminUser.email_verified_at.is_not(None),
        ).order_by(
            AdminUser.display_name.asc(),
            AdminUser.username.asc(),
        ).all()
        trainer_invitations = SupportAgentInvitation.query.options(
            joinedload(SupportAgentInvitation.admin_user)
        ).filter(
            SupportAgentInvitation.admin_user.has(
                AdminUser.role == "support_agent"
            ),
            SupportAgentInvitation.admin_user.has(
                AdminUser.support_knowledge_only.is_(True)
            ),
            SupportAgentInvitation.admin_user.has(AdminUser.deleted_at.is_(None)),
            SupportAgentInvitation.accepted_at.is_(None),
            SupportAgentInvitation.revoked_at.is_(None),
        ).order_by(SupportAgentInvitation.created_at.desc()).all()

    try:
        interaction_details_available = "resolution_details" in {
            column["name"]
            for column in inspect(db.engine).get_columns(
                SupportBotInteraction.__tablename__
            )
        }
    except SQLAlchemyError:
        logger.exception("support_bot_interaction_schema_inspection_failed")
        interaction_details_available = False
    interaction_options = [
        joinedload(SupportBotInteraction.customer_message),
        joinedload(SupportBotInteraction.bot_message),
        joinedload(SupportBotInteraction.conversation),
    ]
    if interaction_details_available:
        interaction_options.append(undefer(SupportBotInteraction.resolution_details))
    interactions = SupportBotInteraction.query.options(
        *interaction_options
    ).order_by(SupportBotInteraction.created_at.desc()).limit(100).all()
    interaction_text_by_id = (
        {
            interaction.id: {
                "customer": redact_support_text(
                    interaction.customer_message.body
                ),
                "assistant": redact_support_text(
                    interaction.bot_message.body,
                    4000,
                ),
            }
            for interaction in interactions
        }
        if is_knowledge_trainer
        else {}
    )
    active_faqs = SupportBotFAQ.query.filter(
        SupportBotFAQ.active.is_(True),
        SupportBotFAQ.status == "active",
    ).order_by(SupportBotFAQ.topic.asc(), SupportBotFAQ.question.asc()).all()

    rendered = render_template(
        "admin/support_knowledge.html",
        title="Support bot knowledge",
        is_knowledge_trainer=is_knowledge_trainer,
        can_manage_trainers=can_manage_trainers,
        trainers=trainers,
        trainer_invitations=trainer_invitations,
        trainer_now=datetime.utcnow(),
        interaction_details_available=interaction_details_available,
        interaction_text_by_id=interaction_text_by_id,
        active_faqs=active_faqs,
        faqs=SupportBotFAQ.query.options(
            selectinload(SupportBotFAQ.canonical_question_variations)
        ).order_by(
            SupportBotFAQ.topic.asc(),
            SupportBotFAQ.question.asc(),
        ).all(),
        unknown_questions=SupportBotUnknownQuestion.query.options(
            joinedload(SupportBotUnknownQuestion.last_conversation),
            joinedload(SupportBotUnknownQuestion.merged_into),
            joinedload(SupportBotUnknownQuestion.linked_faq),
        ).order_by(
            SupportBotUnknownQuestion.status.asc(),
            SupportBotUnknownQuestion.last_seen_at.desc(),
        ).limit(100).all(),
        merge_candidates=SupportBotUnknownQuestion.query.filter(
            SupportBotUnknownQuestion.merged_into_id.is_(None)
        ).order_by(SupportBotUnknownQuestion.last_seen_at.desc()).limit(100).all(),
        relationships=SupportBotKnowledgeRelationship.query.options(
            joinedload(SupportBotKnowledgeRelationship.source_faq),
            joinedload(SupportBotKnowledgeRelationship.target_faq),
        ).order_by(SupportBotKnowledgeRelationship.id.desc()).limit(100).all(),
        interactions=interactions,
        feedback_by_message={
            feedback.message_id: feedback
            for feedback in SupportBotMessageFeedback.query.order_by(
                SupportBotMessageFeedback.updated_at.desc()
            ).limit(100).all()
        },
        knowledge_audits=SupportBotKnowledgeAudit.query.options(
            joinedload(SupportBotKnowledgeAudit.actor_admin)
        ).order_by(
            SupportBotKnowledgeAudit.created_at.desc()
        ).limit(50).all(),
        bot_metrics={
            "interactions": recent_interactions.count(),
            "fallbacks": recent_interactions.filter_by(
                response_source="fallback"
            ).count(),
            "knowledge_replies": recent_interactions.filter_by(
                response_source="approved_knowledge"
            ).count(),
            "escalations": recent_interactions.filter_by(escalated=True).count(),
            "average_latency_ms": round(float(average_latency or 0)),
            "reviewed_answers": SupportBotMessageFeedback.query.filter(
                SupportBotMessageFeedback.updated_at >= since
            ).count(),
            "potential_training": SupportBotMessageFeedback.query.filter(
                SupportBotMessageFeedback.updated_at >= since,
                SupportBotMessageFeedback.label == "potential_training",
            ).count(),
        },
        bot_trends=bot_trends,
        configuration=configuration,
        provider_status=provider_status(),
        support_topics=SUPPORT_TOPICS,
        support_faq_actions=SupportBotFAQ.ACTION_TYPES,
        faq_import_report=faq_import_report,
    )
    response = Response(rendered)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@support_admin_bp.get("/knowledge")
@login_required
def knowledge():
    _require_support_manager()
    return _render_support_knowledge()


def _new_support_faq_csv_report():
    return {
        "total_rows": 0,
        "valid_entries": 0,
        "duplicate_entries": 0,
        "invalid_entries": 0,
        "imported_entries": 0,
        "rows": [],
        "file_error": "",
        "result_message": "",
        "result_category": "success",
        "import_token": "",
    }


def _support_faq_csv_preview_serializer():
    return URLSafeTimedSerializer(
        current_app.config["SECRET_KEY"],
        salt="support-bot-faq-csv-import",
    )


def _normalize_support_faq_question(question):
    normalized = unicodedata.normalize("NFKC", question).casefold()
    return " ".join(normalized.split())


def _validate_support_faq_csv_fields(fields):
    errors = []
    title = str(fields.get("title") or "").strip()
    topic = str(fields.get("topic") or "").strip().lower()
    question = str(fields.get("question") or "").strip()
    variations_raw = str(fields.get("variations") or "")
    keywords = str(fields.get("keywords") or "")
    answer = str(fields.get("answer") or "")
    action_type = (
        str(fields.get("action") or fields.get("action_type") or "answer_only")
        .strip()
        .lower()
        or "answer_only"
    )
    language = str(fields.get("language") or "multi").strip().lower() or "multi"
    priority_raw = str(fields.get("priority") or "").strip()

    title = title or question
    variations = "\n".join(
        variation.strip()
        for variation in re.split(r"[;\r\n]+", variations_raw)
        if variation.strip()
    )

    if topic not in SUPPORT_TOPICS:
        errors.append(
            "Topic must be one of: " + ", ".join(sorted(SUPPORT_TOPICS)) + "."
        )
    if not question or len(question) > 240:
        errors.append("Question must contain 1–240 characters.")
    if not title or len(title) > 240:
        errors.append("Title must contain 1–240 characters.")
    if not answer.strip() or len(answer) > 2000:
        errors.append("Answer must contain 1–2,000 characters.")
    if action_type not in SupportBotFAQ.ACTION_TYPES:
        errors.append("Action must be one of the supported FAQ actions.")
    if len(variations_raw) > 4000:
        errors.append("Question variations cannot exceed 4,000 characters.")
    if len(keywords) > 1000:
        errors.append("Keywords cannot exceed 1,000 characters.")
    if language not in {"multi", "en", "sw", "sheng", "mixed"}:
        errors.append("Language must be multi, en, sw, sheng, or mixed.")
    if len(language) > 24:
        errors.append("Language cannot exceed 24 characters.")

    try:
        priority = int(priority_raw or "0")
    except ValueError:
        errors.append("Priority must be a whole number between -100 and 100.")
        priority = 0
    if not -100 <= priority <= 100:
        errors.append("Priority must be between -100 and 100.")

    if errors:
        return None, errors
    return {
        "title": title,
        "topic": topic,
        "question": question,
        "variations": variations,
        "keywords": keywords,
        "answer": answer,
        "action_type": action_type,
        "language": language,
        "priority": priority,
    }, []


def _parse_support_faq_csv(data):
    report = _new_support_faq_csv_report()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        report["file_error"] = "The CSV must use UTF-8 encoding, with or without a BOM."
        return None, report

    reader = csv.reader(StringIO(text, newline=""), strict=True)
    try:
        headers = next(reader)
    except StopIteration:
        report["file_error"] = "The uploaded CSV is empty."
        return None, report
    except csv.Error:
        report["file_error"] = "The CSV header is malformed."
        return None, report

    normalized_headers = [header.strip().lower() for header in headers]
    if len(normalized_headers) != len(set(normalized_headers)):
        report["file_error"] = "The CSV contains duplicate column names."
        return None, report
    supported = set(_SUPPORT_FAQ_CSV_FIELDS)
    missing = sorted(set(_SUPPORT_FAQ_CSV_REQUIRED_FIELDS) - set(normalized_headers))
    unexpected = sorted(set(normalized_headers) - supported)
    if missing or unexpected:
        problems = []
        if missing:
            problems.append("missing columns: " + ", ".join(missing))
        if unexpected:
            problems.append("unsupported columns: " + ", ".join(unexpected))
        report["file_error"] = (
            "The CSV must contain the supported FAQ columns (" +
            "; ".join(problems) + ")."
        )
        return None, report

    records = []
    row_number = 1
    try:
        for cells in reader:
            row_number += 1
            if not cells or not any(cell.strip() for cell in cells):
                continue
            report["total_rows"] += 1
            fields = {
                header: cells[index] if index < len(cells) else ""
                for index, header in enumerate(normalized_headers)
            }
            structural_error = ""
            if len(cells) != len(normalized_headers):
                structural_error = (
                    f"Expected {len(normalized_headers)} columns, found {len(cells)}."
                )
            records.append({
                "row_number": row_number,
                "fields": fields,
                "structural_error": structural_error,
            })
    except csv.Error:
        report["file_error"] = (
            f"Malformed CSV near line {reader.line_num}. No rows were imported."
        )
        return None, report

    if not records:
        report["file_error"] = "The CSV has headers but no data rows."
        return None, report
    return records, report


def _preview_support_faq_csv_import(records, report):
    existing_questions = {
        _normalize_support_faq_question(question)
        for (question,) in SupportBotFAQ.query.with_entities(
            SupportBotFAQ.question
        ).all()
    }
    seen_questions = {}
    valid_rows = []
    row_reports = []
    duplicate_count = 0
    invalid_count = 0

    for record in records:
        row_number = record["row_number"]
        fields = record["fields"]
        question = str(fields.get("question") or "").strip()
        values, errors = _validate_support_faq_csv_fields(fields)
        if record["structural_error"]:
            errors.insert(0, record["structural_error"])

        if errors:
            status = "invalid"
            details = errors
            invalid_count += 1
        else:
            question_key = _normalize_support_faq_question(values["question"])
            if question_key in existing_questions:
                status = "duplicate"
                details = ["An FAQ with this question already exists."]
                duplicate_count += 1
            elif question_key in seen_questions:
                status = "duplicate"
                details = [
                    f"Duplicate of the valid question in CSV row {seen_questions[question_key]}."
                ]
                duplicate_count += 1
            else:
                status = "valid"
                details = []
                seen_questions[question_key] = row_number
                valid_rows.append({**values, "row_number": row_number})

        row_reports.append({
            "row_number": row_number,
            "question": question[:300] or "(missing question)",
            "action_type": values["action_type"] if values else "answer_only",
            "status": status,
            "details": details,
        })

    report["rows"] = row_reports
    report["valid_entries"] = len(valid_rows)
    report["duplicate_entries"] = duplicate_count
    report["invalid_entries"] = invalid_count
    if valid_rows:
        report["import_token"] = _support_faq_csv_preview_serializer().dumps({
            "valid_rows": valid_rows,
            "rows": row_reports,
            "total_rows": report["total_rows"],
            "duplicate_entries": duplicate_count,
            "invalid_entries": invalid_count,
        })
    return report


@support_admin_bp.get("/knowledge/import/template.csv")
@login_required
def download_support_bot_faq_csv_template():
    _require_support_manager()
    output = StringIO(newline="")
    csv.writer(output, lineterminator="\r\n").writerow(_SUPPORT_FAQ_CSV_FIELDS)
    return Response(
        output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": (
                'attachment; filename="fitystores-support-faq-template.csv"'
            )
        },
    )


@support_admin_bp.post("/knowledge/import/preview")
@login_required
def preview_support_bot_faq_csv_import():
    _require_support_manager()
    report = _new_support_faq_csv_report()
    uploaded = request.files.get("faq_csv")
    if not uploaded or not uploaded.filename:
        report["file_error"] = "Choose a CSV file to preview."
        return _render_support_knowledge(report)
    if not uploaded.filename.lower().endswith(".csv"):
        report["file_error"] = "Choose a file with the .csv extension."
        return _render_support_knowledge(report)

    data = uploaded.read(_SUPPORT_FAQ_CSV_MAX_BYTES + 1)
    if len(data) > _SUPPORT_FAQ_CSV_MAX_BYTES:
        report["file_error"] = "CSV uploads are limited to 256 KiB."
        return _render_support_knowledge(report)

    records, report = _parse_support_faq_csv(data)
    if records is None:
        return _render_support_knowledge(report)
    return _render_support_knowledge(_preview_support_faq_csv_import(records, report))


@support_admin_bp.post("/knowledge/import/confirm")
@login_required
def confirm_support_bot_faq_csv_import():
    admin = _require_support_manager()
    report = _new_support_faq_csv_report()
    token = str(request.form.get("import_token") or "")
    try:
        payload = _support_faq_csv_preview_serializer().loads(
            token,
            max_age=_SUPPORT_FAQ_CSV_PREVIEW_MAX_AGE,
        )
    except BadSignature:
        report["file_error"] = (
            "This import preview is invalid or expired. Upload the CSV again."
        )
        return _render_support_knowledge(report)

    if not isinstance(payload, dict) or not isinstance(payload.get("valid_rows"), list):
        report["file_error"] = "The import preview is invalid. Upload the CSV again."
        return _render_support_knowledge(report)

    report["total_rows"] = int(payload.get("total_rows") or 0)
    report["duplicate_entries"] = int(payload.get("duplicate_entries") or 0)
    report["invalid_entries"] = int(payload.get("invalid_entries") or 0)
    report["rows"] = [
        {
            "row_number": row.get("row_number", 0),
            "question": row.get("question", ""),
            "action_type": row.get("action_type", "answer_only"),
            "status": row.get("status", "invalid"),
            "details": list(row.get("details") or []),
        }
        for row in payload.get("rows", [])
        if isinstance(row, dict)
    ]

    validated_rows = []
    for row in payload["valid_rows"]:
        if not isinstance(row, dict):
            report["file_error"] = "The import preview is invalid. Upload the CSV again."
            return _render_support_knowledge(report)
        values, errors = _validate_support_faq_csv_fields(row)
        try:
            row_number = int(row.get("row_number"))
        except (TypeError, ValueError):
            row_number = 0
        if errors or row_number < 2:
            report["file_error"] = "The import preview is invalid. Upload the CSV again."
            return _render_support_knowledge(report)
        validated_rows.append({**values, "row_number": row_number})

    existing_questions = {
        _normalize_support_faq_question(question)
        for (question,) in SupportBotFAQ.query.with_entities(
            SupportBotFAQ.question
        ).all()
    }
    candidates = []
    seen_questions = set()
    row_reports_by_number = {
        row["row_number"]: row
        for row in report["rows"]
        if isinstance(row.get("row_number"), int)
    }
    for row in validated_rows:
        question_key = _normalize_support_faq_question(row["question"])
        if question_key in existing_questions or question_key in seen_questions:
            row_report = row_reports_by_number.get(row["row_number"])
            if row_report:
                row_report["status"] = "duplicate"
                row_report["details"] = [
                    "An FAQ with this question was added after the preview."
                ]
            report["duplicate_entries"] += 1
        else:
            seen_questions.add(question_key)
            candidates.append(row)

    report["valid_entries"] = len(candidates)
    try:
        for row in candidates:
            faq = SupportBotFAQ(
                title=row["title"],
                topic=row["topic"],
                question=row["question"],
                variations=row["variations"],
                keywords=row["keywords"],
                answer=row["answer"],
                action_type=row["action_type"],
                language=row["language"],
                priority=row["priority"],
                status="draft",
                active=False,
                created_by_admin_id=admin.id,
                updated_by_admin_id=admin.id,
            )
            db.session.add(faq)
            db.session.flush()
            sync_faq_variations(faq, actor_admin_id=admin.id)
            add_knowledge_audit(
                "faq_imported",
                actor_admin_id=admin.id,
                faq_id=faq.id,
                details={"status": "draft", "action_type": faq.action_type},
            )
        if candidates:
            db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception(
            "support_bot_faq_csv_import_failed admin_id=%s rows=%s",
            admin.id,
            len(candidates),
        )
        report["file_error"] = "The import failed and the entire batch was rolled back."
        report["result_category"] = "error"
        report["result_message"] = "No FAQs were imported."
        return _render_support_knowledge(report)

    if candidates:
        invalidate_knowledge_cache()
        imported_numbers = {row["row_number"] for row in candidates}
        for row_report in report["rows"]:
            if row_report["row_number"] in imported_numbers:
                row_report["status"] = "imported"
                row_report["details"] = ["Saved as a draft; review before activation."]
    report["imported_entries"] = len(candidates)
    report["valid_entries"] = len(candidates)
    if candidates:
        report["result_message"] = (
            f"Imported {len(candidates)} FAQ"
            f"{'s' if len(candidates) != 1 else ''} as drafts. "
            "No imported FAQ was activated."
        )
    else:
        report["result_category"] = "warning"
        report["result_message"] = (
            "Nothing new was imported; all valid questions are already in the FAQ library."
        )
    return _render_support_knowledge(report)


def _support_bot_faq_form_data():
    topic = str(request.form.get("topic") or "").strip().lower()
    question = str(request.form.get("question") or "").strip()
    description = str(request.form.get("description") or "").strip()
    answer = str(request.form.get("answer") or "").strip()
    title = str(request.form.get("title") or "").strip() or question
    variations = str(request.form.get("variations") or "").strip()
    keywords = str(request.form.get("keywords") or "").strip()
    language = str(request.form.get("language") or "multi").strip().lower()
    action_type = (
        str(request.form.get("action_type") or "answer_only").strip().lower()
    )
    status = str(request.form.get("status") or "").strip().lower()
    try:
        priority = int(request.form.get("priority") or 0)
    except (TypeError, ValueError):
        return None, "Priority must be a whole number between -100 and 100."
    review_date_raw = str(request.form.get("review_date") or "").strip()
    try:
        review_date = date.fromisoformat(review_date_raw) if review_date_raw else None
    except ValueError:
        return None, "Enter a valid review date."
    if not status:
        status = "active" if request.form.get("active") == "1" else "draft"
    if topic not in SUPPORT_TOPICS:
        return None, "Choose a valid FAQ topic."
    if not question or len(question) > 240:
        return None, "The FAQ question must contain 1–240 characters."
    if not title or len(title) > 240:
        return None, "The FAQ title must contain 1–240 characters."
    if len(description) > 1000:
        return None, "The intent description must be 1,000 characters or fewer."
    if not answer or len(answer) > 2000:
        return None, "The FAQ answer must contain 1–2000 characters."
    if len(variations) > 4000 or len(keywords) > 1000:
        return None, "Question variations or keywords exceed the allowed length."
    if status not in {"draft", "active", "archived"}:
        return None, "Choose Draft, Active, or Archived."
    if language not in {"multi", "en", "sw", "sheng", "mixed"}:
        return None, "Choose a supported FAQ language."
    if action_type not in SupportBotFAQ.ACTION_TYPES:
        return None, "Choose a supported action for this FAQ."
    if not -100 <= priority <= 100:
        return None, "Priority must be between -100 and 100."
    return {
        "title": title,
        "description": description,
        "topic": topic,
        "question": question,
        "answer": answer,
        "action_type": action_type,
        "variations": variations,
        "keywords": keywords,
        "language": language,
        "priority": priority,
        "status": status,
        "review_date": review_date,
        "active": status == "active",
    }, None


def _active_faq_conflict_message(
    question: str,
    variations: str,
    *,
    exclude_faq_id: int | None = None,
) -> str | None:
    if db.engine.dialect.name in {"postgresql", "postgres"}:
        db.session.execute(text("SELECT pg_advisory_xact_lock(724930122)"))
    conflicts = find_active_variation_conflicts(
        question,
        variations,
        exclude_faq_id=exclude_faq_id,
    )
    if not conflicts:
        return None
    examples = "; ".join(
        f"“{item['existing_question']}” ({item['title']})"
        for item in conflicts[:3]
    )
    return (
        "This active intent overlaps existing approved knowledge. Investigate "
        f"and resolve the duplicate before publishing: {examples}."
    )


@support_admin_bp.post("/knowledge/faq")
@login_required
def create_support_bot_faq():
    admin = _require_support_manager()
    values, error = _support_bot_faq_form_data()
    if error:
        flash(error, "error")
        return redirect(url_for("support_admin.knowledge"))
    if admin.support_knowledge_only:
        values["status"] = "draft"
        values["active"] = False
    if values["status"] == "active":
        conflict_message = _active_faq_conflict_message(
            values["question"],
            values["variations"],
        )
        if conflict_message:
            flash(conflict_message, "error")
            return redirect(url_for("support_admin.knowledge"))
    faq = SupportBotFAQ(
        **values,
        created_by_admin_id=admin.id,
        updated_by_admin_id=admin.id,
    )
    db.session.add(faq)
    try:
        db.session.flush()
        sync_faq_variations(faq, actor_admin_id=admin.id)
        if faq.status == "active":
            faq.approved_by_admin_id = admin.id
            faq.approved_at = datetime.utcnow()
        add_knowledge_audit(
            "faq_created",
            actor_admin_id=admin.id,
            faq_id=faq.id,
            reason=str(request.form.get("review_reason") or "").strip(),
            details={"status": faq.status, "action_type": faq.action_type},
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_bot_faq_create_failed admin_id=%s", admin.id)
        flash("The FAQ could not be saved. Please try again.", "error")
    else:
        invalidate_knowledge_cache()
        flash("FAQ added.", "success")
    return redirect(url_for("support_admin.knowledge"))


@support_admin_bp.post("/knowledge/faq/<int:faq_id>")
@login_required
def update_support_bot_faq(faq_id: int):
    admin = _require_support_manager()
    faq = SupportBotFAQ.query.get_or_404(faq_id)
    if admin.support_knowledge_only and faq.status != "draft":
        abort(403)
    values, error = _support_bot_faq_form_data()
    if error:
        flash(error, "error")
        return redirect(url_for("support_admin.knowledge"))
    if admin.support_knowledge_only:
        values["status"] = "draft"
        values["active"] = False
    if values["status"] == "active":
        conflict_message = _active_faq_conflict_message(
            values["question"],
            values["variations"],
            exclude_faq_id=faq.id,
        )
        if conflict_message:
            flash(conflict_message, "error")
            return redirect(url_for("support_admin.knowledge"))
    previous_status = faq.status
    changed_fields = [
        key for key, value in values.items() if getattr(faq, key) != value
    ]
    for key, value in values.items():
        setattr(faq, key, value)
    faq.updated_by_admin_id = admin.id
    try:
        sync_faq_variations(faq, actor_admin_id=admin.id)
        if faq.status == "active" and (
            previous_status != "active" or changed_fields
        ):
            faq.approved_by_admin_id = admin.id
            faq.approved_at = datetime.utcnow()
        event_type = (
            "faq_approved"
            if faq.status == "active" and previous_status != "active"
            else "faq_archived"
            if faq.status == "archived" and previous_status != "archived"
            else "faq_updated"
        )
        add_knowledge_audit(
            event_type,
            actor_admin_id=admin.id,
            faq_id=faq.id,
            reason=str(request.form.get("review_reason") or "").strip(),
            details={
                "previous_status": previous_status,
                "status": faq.status,
                "changed_fields": changed_fields,
            },
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_bot_faq_update_failed faq_id=%s admin_id=%s", faq.id, admin.id)
        flash("The FAQ could not be updated. Please try again.", "error")
    else:
        invalidate_knowledge_cache()
        flash("FAQ updated.", "success")
    return redirect(url_for("support_admin.knowledge"))


def _support_bot_interaction_segment(
    interaction_id: int,
    segment_index: int,
) -> tuple[SupportBotInteraction, dict]:
    try:
        columns = {
            column["name"]
            for column in inspect(db.engine).get_columns(
                SupportBotInteraction.__tablename__
            )
        }
    except SQLAlchemyError:
        logger.exception(
            "support_bot_interaction_schema_inspection_failed interaction_id=%s",
            interaction_id,
        )
        abort(503)
    if "resolution_details" not in columns:
        abort(
            503,
            description=(
                "Multi-intent investigation details are not installed. Run the "
                "backup-confirmed support bot migration before using this action."
            ),
        )
    interaction = SupportBotInteraction.query.options(
        undefer(SupportBotInteraction.resolution_details)
    ).get_or_404(interaction_id)
    details = interaction.resolution_details or {}
    items = details.get("items") if isinstance(details, dict) else None
    if not isinstance(items, list) or not 0 <= segment_index < len(items):
        abort(404)
    segment = items[segment_index]
    if not isinstance(segment, dict):
        abort(404)
    return interaction, segment


@support_admin_bp.post("/knowledge/interaction/<int:interaction_id>/variation")
@login_required
def propose_support_bot_faq_variation(interaction_id: int):
    admin = _require_support_manager()
    try:
        segment_index = int(request.form.get("segment_index", ""))
        faq_id = int(request.form.get("faq_id", ""))
    except (TypeError, ValueError):
        abort(400)
    interaction, segment = _support_bot_interaction_segment(
        interaction_id,
        segment_index,
    )
    question = str(segment.get("text") or "").strip()
    normalized_question = normalized_text(question)[:1000]
    faq = SupportBotFAQ.query.filter_by(
        id=faq_id,
        active=True,
        status="active",
    ).first()
    if (
        not question
        or len(question) > 2000
        or not normalized_question
        or not faq
    ):
        abort(400)

    existing = SupportBotFAQVariation.query.filter_by(
        faq_id=faq.id,
        normalized_question=normalized_question,
    ).first()
    if existing and existing.status != "archived":
        flash("That intent already has this question variation.", "error")
        return redirect(url_for("support_admin.knowledge"))

    conflicts = find_active_variation_conflicts(
        question,
        "",
        exclude_faq_id=faq.id,
    )
    if conflicts:
        add_knowledge_audit(
            "variation_conflict_detected",
            actor_admin_id=admin.id,
            faq_id=faq.id,
            details={
                "source_interaction_id": interaction.id,
                "segment_index": segment_index,
                "question": question,
                "conflicts": conflicts[:10],
            },
        )
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception(
                "support_bot_variation_conflict_record_failed interaction_id=%s",
                interaction.id,
            )
            flash("The possible conflict could not be recorded.", "error")
        else:
            titles = ", ".join(
                str(conflict.get("title") or conflict.get("question") or "")
                for conflict in conflicts[:3]
            )
            flash(
                "This wording may conflict with another active intent"
                + (f": {titles}" if titles else "")
                + ". Review the mapping before proposing it.",
                "error",
            )
        return redirect(url_for("support_admin.knowledge"))

    variation = existing or SupportBotFAQVariation(
        faq_id=faq.id,
        created_by_admin_id=admin.id,
    )
    variation.question = question
    variation.normalized_question = normalized_question
    variation.status = "draft"
    variation.is_primary = False
    variation.updated_by_admin_id = admin.id
    db.session.add(variation)
    try:
        db.session.flush()
        add_knowledge_audit(
            "variation_suggested",
            actor_admin_id=admin.id,
            faq_id=faq.id,
            variation_id=variation.id,
            details={
                "source_interaction_id": interaction.id,
                "segment_index": segment_index,
            },
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception(
            "support_bot_variation_proposal_failed interaction_id=%s faq_id=%s",
            interaction.id,
            faq.id,
        )
        flash("The question variation could not be proposed.", "error")
    else:
        flash(
            "Question variation saved as a draft for manager review.",
            "success",
        )
    return redirect(url_for("support_admin.knowledge"))


@support_admin_bp.post("/knowledge/variation/<int:variation_id>/approve")
@login_required
def approve_support_bot_faq_variation(variation_id: int):
    admin = _require_support_knowledge_admin()
    variation = SupportBotFAQVariation.query.filter_by(
        id=variation_id
    ).with_for_update().first_or_404()
    faq = db.session.get(SupportBotFAQ, variation.faq_id)
    if variation.status != "draft" or not faq or faq.status != "active":
        flash("Only a draft variation for an active intent can be approved.", "error")
        return redirect(url_for("support_admin.knowledge"))
    conflict_message = _active_faq_conflict_message(
        variation.question,
        "",
        exclude_faq_id=faq.id,
    )
    if conflict_message:
        flash(conflict_message, "error")
        return redirect(url_for("support_admin.knowledge"))

    updated_variations = "\n".join(
        item
        for item in (faq.variations or "", variation.question)
        if item
    )
    if len(updated_variations) > 4000:
        flash(
            "This intent has reached the 4,000-character variations limit. "
            "Edit its existing variations before approving another.",
            "error",
        )
        return redirect(url_for("support_admin.knowledge"))
    faq.variations = updated_variations
    faq.updated_by_admin_id = admin.id
    variation.status = "active"
    variation.updated_by_admin_id = admin.id
    try:
        sync_faq_variations(faq, actor_admin_id=admin.id)
        add_knowledge_audit(
            "variation_approved",
            actor_admin_id=admin.id,
            faq_id=faq.id,
            variation_id=variation.id,
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception(
            "support_bot_variation_approval_failed variation_id=%s admin_id=%s",
            variation.id,
            admin.id,
        )
        flash("The question variation could not be approved.", "error")
    else:
        invalidate_knowledge_cache()
        flash("Question variation approved and added to the active intent.", "success")
    return redirect(url_for("support_admin.knowledge"))


@support_admin_bp.post(
    "/knowledge/interaction/<int:interaction_id>/mapping-issue"
)
@login_required
def report_support_bot_mapping_issue(interaction_id: int):
    admin = _require_support_manager()
    try:
        segment_index = int(request.form.get("segment_index", ""))
        faq_id = int(request.form.get("faq_id", ""))
    except (TypeError, ValueError):
        abort(400)
    interaction, segment = _support_bot_interaction_segment(
        interaction_id,
        segment_index,
    )
    candidate_ids = {
        candidate.get("id")
        for candidate in segment.get("candidate_matches", [])
        if isinstance(candidate, dict)
    }
    if faq_id not in candidate_ids:
        abort(400)
    reason = str(request.form.get("reason") or "").strip()
    if len(reason) > 500:
        flash("Correction notes must be 500 characters or fewer.", "error")
        return redirect(url_for("support_admin.knowledge"))
    add_knowledge_audit(
        "intent_mapping_marked_incorrect",
        actor_admin_id=admin.id,
        faq_id=faq_id,
        details={
            "source_interaction_id": interaction.id,
            "segment_index": segment_index,
            "segment": str(segment.get("text") or "")[:1000],
        },
        reason=reason,
    )
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception(
            "support_bot_mapping_issue_record_failed interaction_id=%s faq_id=%s",
            interaction.id,
            faq_id,
        )
        flash("The incorrect mapping could not be recorded.", "error")
    else:
        flash(
            "Incorrect intent mapping recorded for manager review.",
            "success",
        )
    return redirect(url_for("support_admin.knowledge"))


@support_admin_bp.post("/knowledge/unknown/<int:unknown_id>")
@login_required
def update_support_bot_unknown_question(unknown_id: int):
    admin = _require_support_manager()
    unknown = SupportBotUnknownQuestion.query.get_or_404(unknown_id)
    if unknown.merged_into_id is not None:
        flash("This question was merged into another entry and cannot be reopened.", "error")
        return redirect(url_for("support_admin.knowledge"))
    requested_status = str(request.form.get("status") or "").strip().lower()
    if requested_status not in {"new", "reviewed"}:
        abort(400)
    admin_notes = (
        str(request.form.get("admin_notes") or "").strip()
        if "admin_notes" in request.form
        else unknown.admin_notes
    )
    if len(admin_notes) > 5000:
        flash("Admin notes must be 5,000 characters or fewer.", "error")
        return redirect(url_for("support_admin.knowledge"))
    previous_status = unknown.status
    update_unknown_question_status(
        unknown,
        admin_id=admin.id,
        reviewed=requested_status == "reviewed",
    )
    unknown.admin_notes = admin_notes
    try:
        if previous_status != requested_status:
            add_knowledge_audit(
                "unknown_question_reviewed",
                actor_admin_id=admin.id,
                unknown_question_id=unknown.id,
                details={
                    "previous_status": previous_status,
                    "status": requested_status,
                },
            )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception(
            "support_bot_unknown_update_failed unknown_id=%s admin_id=%s",
            unknown.id,
            admin.id,
        )
        flash("The question status could not be updated. Please try again.", "error")
    else:
        flash("Unknown question marked " + requested_status + ".", "success")
    return redirect(url_for("support_admin.knowledge"))


@support_admin_bp.post("/knowledge/unknown/<int:unknown_id>/convert")
@login_required
def convert_support_bot_unknown_question(unknown_id: int):
    admin = _require_support_manager()
    unknown = SupportBotUnknownQuestion.query.filter_by(
        id=unknown_id
    ).with_for_update().first_or_404()
    if unknown.linked_faq_id or unknown.merged_into_id:
        flash("This question has already been converted or merged.", "error")
        return redirect(url_for("support_admin.knowledge"))
    topic = str(request.form.get("topic") or "general").strip().lower()
    answer = str(request.form.get("answer") or "").strip()
    title = str(request.form.get("title") or unknown.question).strip()
    variations = str(request.form.get("variations") or "").strip()
    keywords = str(request.form.get("keywords") or "").strip()
    action_type = (
        str(request.form.get("action_type") or "answer_only").strip().lower()
    )
    if topic not in SUPPORT_TOPICS:
        flash("Choose a valid FAQ topic.", "error")
        return redirect(url_for("support_admin.knowledge"))
    if action_type not in SupportBotFAQ.ACTION_TYPES:
        flash("Choose a supported action for this FAQ.", "error")
        return redirect(url_for("support_admin.knowledge"))
    if not answer or len(answer) > 2000 or len(title) > 240:
        flash("Enter a title and an approved answer of 1–2,000 characters.", "error")
        return redirect(url_for("support_admin.knowledge"))
    if len(variations) > 4000 or len(keywords) > 1000:
        flash("Question variations or keywords exceed the allowed length.", "error")
        return redirect(url_for("support_admin.knowledge"))

    faq = SupportBotFAQ(
        title=title or unknown.question,
        description="",
        topic=topic,
        question=unknown.question[:240],
        variations=variations,
        keywords=keywords,
        answer=answer,
        action_type=action_type,
        language="multi",
        status="draft",
        active=False,
        created_by_admin_id=admin.id,
        updated_by_admin_id=admin.id,
    )
    db.session.add(faq)
    db.session.flush()
    sync_faq_variations(
        faq,
        actor_admin_id=admin.id,
        source_unknown_question_id=unknown.id,
    )
    unknown.linked_faq_id = faq.id
    update_unknown_question_status(unknown, admin_id=admin.id, reviewed=True)
    add_knowledge_audit(
        "unknown_converted",
        actor_admin_id=admin.id,
        faq_id=faq.id,
        unknown_question_id=unknown.id,
        reason=str(request.form.get("review_reason") or "").strip(),
        details={"status": "draft", "action_type": action_type},
    )
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception(
            "support_bot_unknown_convert_failed unknown_id=%s admin_id=%s",
            unknown.id,
            admin.id,
        )
        flash("The draft FAQ could not be created. Please try again.", "error")
    else:
        invalidate_knowledge_cache()
        flash("Draft FAQ created from the redacted question. Review and activate it when ready.", "success")
    return redirect(url_for("support_admin.knowledge"))


@support_admin_bp.post("/knowledge/unknown/<int:unknown_id>/merge")
@login_required
def merge_support_bot_unknown_question(unknown_id: int):
    admin = _require_support_manager()
    source = SupportBotUnknownQuestion.query.filter_by(
        id=unknown_id
    ).with_for_update().first_or_404()
    try:
        target_id = int(request.form.get("target_id") or 0)
    except (TypeError, ValueError):
        abort(400)
    target = SupportBotUnknownQuestion.query.filter_by(
        id=target_id
    ).with_for_update().first_or_404()
    if (
        source.id == target.id
        or source.merged_into_id is not None
        or target.merged_into_id is not None
    ):
        flash("Choose a different unanswered question that has not already been merged.", "error")
        return redirect(url_for("support_admin.knowledge"))

    target.occurrences += source.occurrences
    target.last_seen_at = max(target.last_seen_at, source.last_seen_at)
    source.merged_into_id = target.id
    source.admin_notes = str(request.form.get("admin_notes") or "").strip()[:5000]
    update_unknown_question_status(source, admin_id=admin.id, reviewed=True)
    try:
        add_knowledge_audit(
            "unknown_questions_merged",
            actor_admin_id=admin.id,
            unknown_question_id=source.id,
            details={"target_unknown_question_id": target.id},
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception(
            "support_bot_unknown_merge_failed source_id=%s target_id=%s admin_id=%s",
            source.id,
            target.id,
            admin.id,
        )
        flash("The unanswered questions could not be merged. Please try again.", "error")
    else:
        flash("Unanswered questions merged; occurrence counts were combined.", "success")
    return redirect(url_for("support_admin.knowledge"))


@support_admin_bp.post("/knowledge/feedback/<int:message_id>")
@login_required
def label_support_bot_response(message_id: int):
    admin = _require_support_manager()
    interaction = SupportBotInteraction.query.filter_by(
        bot_message_id=message_id
    ).first_or_404()
    label = str(request.form.get("label") or "").strip().lower()
    allowed_labels = {
        "good_answer", "incorrect_answer", "missing_information",
        "needs_clarification", "human_only", "potential_training",
    }
    notes = str(request.form.get("notes") or "").strip()
    if label not in allowed_labels or len(notes) > 500:
        flash("Choose a valid feedback label and keep notes to 500 characters.", "error")
        return redirect(url_for("support_admin.knowledge"))
    if admin.support_knowledge_only:
        notes = redact_support_text(notes, 500)
    feedback = SupportBotMessageFeedback.query.filter_by(
        message_id=message_id
    ).first()
    if feedback is None:
        feedback = SupportBotMessageFeedback(
            conversation_id=interaction.conversation_id,
            message_id=message_id,
        )
        db.session.add(feedback)
    feedback.reviewer_admin_id = admin.id
    feedback.label = label
    feedback.notes = notes
    try:
        add_knowledge_audit(
            "response_feedback",
            actor_admin_id=admin.id,
            faq_id=interaction.resolved_faq_id,
            details={"message_id": message_id, "label": label},
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception(
            "support_bot_feedback_save_failed message_id=%s admin_id=%s",
            message_id,
            admin.id,
        )
        flash("The response feedback could not be saved.", "error")
    else:
        flash("Response feedback saved.", "success")
    return redirect(url_for("support_admin.knowledge"))


@support_admin_bp.post("/knowledge/interaction/<int:interaction_id>/train")
@login_required
def train_support_bot_from_interaction(interaction_id: int):
    admin = _require_support_manager()
    interaction = SupportBotInteraction.query.options(
        joinedload(SupportBotInteraction.customer_message),
        joinedload(SupportBotInteraction.bot_message),
    ).get_or_404(interaction_id)
    topic = str(request.form.get("topic") or interaction.topic).strip().lower()
    question = safe_provider_text(
        str(request.form.get("question") or interaction.customer_message.body)
    )[:240]
    answer = safe_provider_text(
        str(request.form.get("answer") or interaction.bot_message.body)
    )[:2000]
    title = str(request.form.get("title") or question).strip()[:240]
    action_type = (
        str(request.form.get("action_type") or "answer_only").strip().lower()
    )
    if admin.support_knowledge_only:
        question = redact_support_text(question, 240)
        answer = redact_support_text(answer, 2000)
        title = redact_support_text(title, 240)
    if (
        topic not in SUPPORT_TOPICS
        or not question
        or not answer
        or action_type not in SupportBotFAQ.ACTION_TYPES
    ):
        flash(
            "Enter a valid topic, question, answer, and action to create training content.",
            "error",
        )
        return redirect(url_for("support_admin.knowledge"))
    faq = SupportBotFAQ(
        title=title or question,
        description="",
        topic=topic,
        question=question,
        variations="",
        keywords="",
        answer=answer,
        action_type=action_type,
        language=interaction.language
        if interaction.language in {"en", "sw", "sheng", "mixed"}
        else "multi",
        status="draft",
        active=False,
        created_by_admin_id=admin.id,
        updated_by_admin_id=admin.id,
    )
    db.session.add(faq)
    try:
        db.session.flush()
        sync_faq_variations(faq, actor_admin_id=admin.id)
        add_knowledge_audit(
            "interaction_trained",
            actor_admin_id=admin.id,
            faq_id=faq.id,
            details={
                "status": "draft",
                "source_interaction_id": interaction.id,
                "action_type": action_type,
            },
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception(
            "support_bot_interaction_training_failed interaction_id=%s admin_id=%s",
            interaction.id,
            admin.id,
        )
        flash("The training draft could not be saved.", "error")
    else:
        invalidate_knowledge_cache()
        flash("Training draft created. Review and activate it in the FAQ library.", "success")
    return redirect(url_for("support_admin.knowledge"))


@support_admin_bp.post("/knowledge/relationships")
@login_required
def create_support_bot_relationship():
    admin = _require_support_knowledge_admin()
    try:
        source_id = int(request.form.get("source_faq_id") or 0)
        target_id = int(request.form.get("target_faq_id") or 0)
    except (TypeError, ValueError):
        abort(400)
    relationship_type = str(request.form.get("relationship_type") or "").strip().lower()
    allowed_types = {"related", "depends_on", "follow_up", "alternative", "contradicts"}
    if source_id == target_id or relationship_type not in allowed_types:
        flash("Choose two different FAQs and a valid relationship type.", "error")
        return redirect(url_for("support_admin.knowledge"))
    source = SupportBotFAQ.query.get_or_404(source_id)
    target = SupportBotFAQ.query.get_or_404(target_id)
    relationship = SupportBotKnowledgeRelationship.query.filter_by(
        source_faq_id=source.id,
        target_faq_id=target.id,
        relationship_type=relationship_type,
    ).first()
    if relationship:
        flash("That knowledge relationship already exists.", "error")
        return redirect(url_for("support_admin.knowledge"))
    db.session.add(
        SupportBotKnowledgeRelationship(
            source_faq_id=source.id,
            target_faq_id=target.id,
            relationship_type=relationship_type,
            created_by_admin_id=admin.id,
        )
    )
    try:
        add_knowledge_audit(
            "relationship_created",
            actor_admin_id=admin.id,
            faq_id=source.id,
            details={
                "target_faq_id": target.id,
                "relationship_type": relationship_type,
            },
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_bot_relationship_create_failed admin_id=%s", admin.id)
        flash("The knowledge relationship could not be saved.", "error")
    else:
        invalidate_knowledge_cache()
        flash("Knowledge relationship added.", "success")
    return redirect(url_for("support_admin.knowledge"))


@support_admin_bp.post("/knowledge/relationships/<int:relationship_id>/delete")
@login_required
def delete_support_bot_relationship(relationship_id: int):
    admin = _require_support_knowledge_admin()
    relationship = SupportBotKnowledgeRelationship.query.get_or_404(relationship_id)
    source_id = relationship.source_faq_id
    target_id = relationship.target_faq_id
    relationship_type = relationship.relationship_type
    db.session.delete(relationship)
    try:
        add_knowledge_audit(
            "relationship_deleted",
            actor_admin_id=admin.id,
            faq_id=source_id,
            details={
                "target_faq_id": target_id,
                "relationship_type": relationship_type,
            },
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception(
            "support_bot_relationship_delete_failed relationship_id=%s",
            relationship_id,
        )
        flash("The knowledge relationship could not be removed.", "error")
    else:
        invalidate_knowledge_cache()
        flash("Knowledge relationship removed.", "success")
    return redirect(url_for("support_admin.knowledge"))


@support_admin_bp.post("/knowledge/settings")
@login_required
def update_support_bot_settings():
    admin = _require_support_knowledge_admin()
    try:
        threshold = float(request.form.get("confidence_threshold") or "")
        max_results = int(request.form.get("max_results") or "")
    except (TypeError, ValueError):
        flash("Enter a valid confidence threshold and result limit.", "error")
        return redirect(url_for("support_admin.knowledge"))
    if not 0 <= threshold <= 1 or not 1 <= max_results <= 10:
        flash("Confidence must be 0–1 and results must be 1–10.", "error")
        return redirect(url_for("support_admin.knowledge"))
    configuration = db.session.get(SupportBotConfiguration, 1)
    if configuration is None:
        configuration = SupportBotConfiguration(id=1)
        db.session.add(configuration)
    configuration.confidence_threshold = threshold
    configuration.max_results = max_results
    configuration.generation_enabled = request.form.get("generation_enabled") == "1"
    configuration.updated_by_admin_id = admin.id
    try:
        add_knowledge_audit(
            "settings_updated",
            actor_admin_id=admin.id,
            details={
                "confidence_threshold": threshold,
                "max_results": max_results,
                "generation_enabled": configuration.generation_enabled,
            },
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_bot_settings_save_failed admin_id=%s", admin.id)
        flash("The bot settings could not be saved.", "error")
    else:
        invalidate_knowledge_cache()
        flash("Support bot settings saved.", "success")
    return redirect(url_for("support_admin.knowledge"))


@support_admin_bp.post("/knowledge/reindex")
@login_required
def reindex_support_bot_knowledge():
    _require_support_knowledge_admin()
    try:
        indexed, failed = reindex_active_knowledge()
    except SupportBotProviderError as exc:
        flash(str(exc), "error")
    else:
        flash(f"Embedding reindex complete: {indexed} indexed, {failed} failed.", "success")
    return redirect(url_for("support_admin.knowledge"))


@support_admin_bp.post("/knowledge/playground")
@login_required
def run_support_bot_playground():
    admin = _require_support_manager()
    payload = request.get_json(silent=True) or request.form
    question = str(payload.get("question") or "").strip()
    topic = str(payload.get("topic") or "general").strip().lower()
    if not question or len(question) > 1000:
        return jsonify({"error": "Enter a question of 1–1,000 characters."}), 400
    if topic not in SUPPORT_TOPICS:
        return jsonify({"error": "Choose a valid topic."}), 400
    try:
        result = retrieval_diagnostics(question, topic)
    except (SQLAlchemyError, SupportBotProviderError):
        logger.exception("support_bot_playground_failed admin_id=%s", admin.id)
        return jsonify({"error": "The playground could not evaluate this question."}), 503
    return jsonify(result)


@support_admin_bp.post("/knowledge/preview")
@login_required
def preview_support_bot_knowledge():
    admin = _require_support_manager()
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = request.form
    question = str(payload.get("question") or "").strip()
    variations = str(payload.get("variations") or "").strip()
    keywords = str(payload.get("keywords") or "").strip()
    answer = str(payload.get("answer") or "").strip()
    if not question or len(question) > 240:
        return jsonify({"error": "Enter a question of 1–240 characters."}), 400
    if len(variations) > 4000 or len(keywords) > 1000 or len(answer) > 2000:
        return jsonify({"error": "Question variations, keywords, or answer exceed the allowed length."}), 400
    if admin.support_knowledge_only:
        question = redact_support_text(question, 240)
        variations = redact_support_text(variations, 4000)
        keywords = redact_support_text(keywords, 1000)
        answer = redact_support_text(answer, 2000)

    identifiers = {}
    for field in ("faq_id", "unknown_id"):
        raw_value = str(payload.get(field) or "").strip()
        if not raw_value:
            identifiers[field] = None
            continue
        try:
            identifiers[field] = int(raw_value)
        except ValueError:
            return jsonify({"error": "The preview request contains an invalid entry ID."}), 400
        if identifiers[field] <= 0:
            return jsonify({"error": "The preview request contains an invalid entry ID."}), 400

    try:
        matches = preview_support_knowledge_matches(
            question,
            variations=variations,
            keywords=keywords,
            answer=answer,
            exclude_faq_id=identifiers["faq_id"],
            exclude_unknown_id=identifiers["unknown_id"],
        )
    except SQLAlchemyError:
        logger.exception(
            "support_bot_knowledge_preview_failed admin_id=%s",
            admin.id,
        )
        return jsonify({"error": "Existing support knowledge could not be checked. Please try again."}), 503
    return jsonify(matches)


@support_admin_bp.post("/api/agent/presence")
@login_required
def update_agent_presence():
    admin = _require_support_admin()
    payload = request.get_json(silent=True) or request.form
    requested_status = str(payload.get("status") or "").strip().lower()
    release_active = str(payload.get("release_active") or "").lower() in {"1", "true", "yes"}
    if requested_status not in {"available", "busy", "away"}:
        return jsonify({"error": "Choose Available, Busy, or Away."}), 400
    if release_active and (admin.role != "support_agent" or requested_status != "away"):
        return jsonify({"error": "Only a support agent leaving the inbox can release active chats."}), 400
    if not allow_support_action(
        "support_presence",
        str(admin.id),
        limit=8,
        window_minutes=1,
    ):
        return jsonify({"error": "Please wait a moment before changing your availability again."}), 429

    now = datetime.utcnow()
    released = []
    assigned = None
    dispatched = []
    effective_status = requested_status
    try:
        presence = _set_agent_presence(admin, requested_status, now)
        if release_active:
            released = SupportConversation.query.filter_by(
                assigned_admin_id=admin.id,
                status="assigned",
            ).all()
            for conversation in released:
                conversation.assigned_admin_id = None
                conversation.status = "waiting"
                conversation.updated_at = now
        active_count = SupportConversation.query.filter_by(
            assigned_admin_id=admin.id,
            status="assigned",
        ).count()
        if admin.role == "support_agent" and active_count:
            effective_status = "busy"
        presence.status = effective_status
        presence.heartbeat_at = now
        dispatched = _dispatch_waiting_conversations(now)
        if effective_status == "available" and admin.role == "support_agent":
            assigned = next(
                (
                    conversation for conversation in dispatched
                    if conversation.assigned_admin_id == admin.id
                ),
                None,
            )
            effective_status = presence.status
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_agent_presence_update_failed admin_id=%s", admin.id)
        return jsonify({"error": "Your availability could not be updated. Please try again."}), 503

    dispatched_ids = {conversation.public_id for conversation in dispatched}
    for conversation in released:
        if conversation.public_id not in dispatched_ids:
            socketio.emit(
                "queue_update",
                {"conversation_id": conversation.public_id, "status": "waiting"},
                to="support-agents",
                namespace="/support",
            )
    for conversation in dispatched:
        _emit_assigned_conversation(conversation)
    _broadcast_agent_presence(now)

    response = {"status": effective_status, "released_conversations": len(released)}
    if assigned:
        response["assigned_conversation"] = conversation_payload(assigned)
    if (
        requested_status in {"available", "away"}
        and effective_status == "busy"
        and not assigned
    ):
        response["message"] = "Finish or transfer your active conversation before changing your status."
    return jsonify(response)


@support_admin_bp.get("/api/conversations")
@login_required
def admin_conversations():
    admin = _require_support_admin()
    query = SupportConversation.query
    conversations = query.order_by(
        SupportConversation.last_message_at.desc(),
    ).options(
        selectinload(SupportConversation.account),
        selectinload(SupportConversation.assigned_admin),
    ).all()
    if not conversations:
        return jsonify({"conversations": []})

    conversation_ids = [conversation.id for conversation in conversations]
    latest_message_ids = db.session.query(
        func.max(SupportMessage.id).label("message_id")
    ).filter(
        SupportMessage.conversation_id.in_(conversation_ids)
    ).group_by(
        SupportMessage.conversation_id
    ).subquery()
    last_messages = SupportMessage.query.join(
        latest_message_ids,
        SupportMessage.id == latest_message_ids.c.message_id,
    ).options(
        selectinload(SupportMessage.attachment),
    ).all()
    last_messages_by_conversation = {
        message.conversation_id: message for message in last_messages
    }

    notification_keys = [
        f"support_request:{conversation.public_id}"
        for conversation in conversations
    ]
    notifications = EmailMessage.query.filter(
        EmailMessage.idempotency_key.in_(notification_keys)
    ).all()
    notification_status_by_key = {
        email.idempotency_key: email.status for email in notifications
    }

    result = []
    for conversation in conversations:
        item = conversation_payload(conversation)
        item["customer_name"] = (
            f"{conversation.customer_first_name} {conversation.customer_last_name}".strip()
            or (conversation.account.display_name if conversation.account else "Customer")
        )
        item["customer_email"] = conversation.account.email if conversation.account else None
        item["notification_status"] = conversation.notification_status
        item["notification_status"] = notification_status_by_key.get(
            f"support_request:{conversation.public_id}",
            item["notification_status"],
        )
        last_message = last_messages_by_conversation.get(conversation.id)
        item["last_message"] = message_payload(last_message) if last_message else None
        result.append(item)
    return jsonify({"conversations": result})


@support_admin_bp.get("/api/conversations/<public_id>")
@login_required
def admin_conversation_detail(public_id: str):
    admin = _require_support_admin()
    conversation = SupportConversation.query.options(
        selectinload(SupportConversation.account),
        selectinload(SupportConversation.assigned_admin),
    ).filter_by(public_id=public_id).first_or_404()
    if not can_access_support_conversation(admin, conversation):
        abort(404)
    last_message = SupportMessage.query.filter_by(
        conversation_id=conversation.id
    ).options(
        selectinload(SupportMessage.attachment),
    ).order_by(
        SupportMessage.id.desc()
    ).first()
    email = EmailMessage.query.filter_by(
        idempotency_key=f"support_request:{conversation.public_id}"
    ).first()
    item = conversation_payload(conversation)
    item["customer_name"] = (
        f"{conversation.customer_first_name} {conversation.customer_last_name}".strip()
        or (conversation.account.display_name if conversation.account else "Customer")
    )
    item["customer_email"] = conversation.account.email if conversation.account else None
    item["notification_status"] = (
        email.status if email else conversation.notification_status
    )
    item["last_message"] = message_payload(last_message) if last_message else None
    return jsonify({"conversation": item})


@support_admin_bp.get("/api/conversations/<public_id>/messages")
@login_required
def admin_messages(public_id: str):
    admin = _require_support_admin()
    conversation = SupportConversation.query.filter_by(public_id=public_id).first_or_404()
    if not can_access_support_conversation(admin, conversation):
        abort(404)
    try:
        after_id = max(0, int(request.args.get("after", "0")))
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid message cursor."}), 400
    messages = SupportMessage.query.filter(
        SupportMessage.conversation_id == conversation.id,
        SupportMessage.id > after_id,
    ).options(selectinload(SupportMessage.attachment)).order_by(
        SupportMessage.id
    ).limit(100).all()
    return jsonify(
        {
            "conversation": conversation_payload(conversation),
            "messages": [message_payload(item) for item in messages],
        }
    )


@support_admin_bp.get("/api/conversations/<public_id>/transcript")
@login_required
def admin_transcript(public_id: str):
    admin = _require_support_admin()
    conversation = SupportConversation.query.filter_by(public_id=public_id).first_or_404()
    if not can_access_support_conversation(admin, conversation):
        abort(404)
    return _support_transcript_response(conversation)


@support_admin_bp.get("/api/agents/available")
@login_required
def available_agents():
    actor = _require_support_admin()
    targets = AdminUser.query.filter(
        AdminUser.role.in_({"owner", "admin", "support_agent"}),
        AdminUser.active.is_(True),
        AdminUser.deleted_at.is_(None),
        AdminUser.support_knowledge_only.is_(False),
    ).order_by(
        AdminUser.display_name.asc(),
        AdminUser.username.asc(),
    ).all()
    active_rows = db.session.query(
        SupportConversation.assigned_admin_id,
        func.count(SupportConversation.id),
    ).filter(
        SupportConversation.status == "assigned",
        SupportConversation.assigned_admin_id.is_not(None),
    ).group_by(SupportConversation.assigned_admin_id).all()
    active_counts = dict(active_rows)
    eligible = []
    for target in targets:
        presence = db.session.get(SupportAgentPresence, target.id)
        active_conversations = active_counts.get(target.id, 0)
        presence_is_online = bool(
            presence and presence_is_fresh(presence.heartbeat_at)
        )
        availability = (
            presence.status
            if presence is not None and presence_is_online
            else "offline"
        )
        is_admin = target.role in {"owner", "admin"}
        if target.id == actor.id or (
            not is_admin
            and (
                not presence_is_online
                or presence is None
                or presence.status != "available"
                or active_conversations
            )
        ):
            continue
        eligible.append(
            {
                "id": target.id,
                "name": target.display_name or target.username,
                "role": target.role,
                "availability": availability,
                "active_conversations": active_conversations,
            }
        )
    return jsonify({"agents": eligible})


@support_admin_bp.route("/api/conversations/<public_id>/internal-notes", methods=["GET", "POST"])
@login_required
def conversation_internal_notes(public_id: str):
    admin = _require_support_admin()
    conversation = SupportConversation.query.filter_by(public_id=public_id).first_or_404()
    if not can_access_support_conversation(admin, conversation):
        abort(404)
    if admin.role == "support_agent" and not (
        conversation.escalation_requested_at
        and (
            conversation.assigned_admin_id == admin.id
            or (
                conversation.assigned_admin_id is None
                and conversation.status == "waiting"
            )
        )
    ):
        abort(404)
    if request.method == "POST":
        body = " ".join(str((request.get_json(silent=True) or {}).get("body") or "").split())
        if not body or len(body) > 2000:
            return jsonify({"error": "Internal notes must contain 1–2000 characters."}), 400
        note = SupportInternalNote(
            conversation_id=conversation.id,
            author_admin_id=admin.id,
            author_name=admin.display_name or admin.username,
            body=body,
        )
        try:
            db.session.add(note)
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception("support_internal_note_create_failed conversation_id=%s", conversation.id)
            return jsonify({"error": "The internal note could not be saved."}), 503
        return jsonify(
            {
                "note": {
                    "id": note.id,
                    "author_name": note.author_name,
                    "body": note.body,
                    "created_at": note.created_at.isoformat() + "Z",
                }
            }
        ), 201
    notes = SupportInternalNote.query.filter_by(
        conversation_id=conversation.id
    ).order_by(SupportInternalNote.id.asc()).all()
    return jsonify(
        {
            "notes": [
                {
                    "id": note.id,
                    "author_name": note.author_name,
                    "body": note.body,
                    "created_at": note.created_at.isoformat() + "Z",
                }
                for note in notes
            ]
        }
    )


@support_admin_bp.post("/api/conversations/<public_id>/transfer")
@login_required
def transfer_conversation(public_id: str):
    actor = _require_support_admin()
    conversation = SupportConversation.query.filter_by(public_id=public_id).first_or_404()
    if not can_access_support_conversation(actor, conversation):
        abort(404)
    if not conversation.escalation_requested_at or conversation.status == "closed":
        return jsonify({"error": "Only an open conversation with a support request can be transferred."}), 409
    if (
        actor.role == "support_agent"
        and conversation.assigned_admin_id != actor.id
    ):
        return jsonify({"error": "Only the assigned agent can transfer this conversation."}), 403
    payload = request.get_json(silent=True) or {}
    try:
        target_id = int(payload.get("agent_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "Choose a support team member."}), 400
    if target_id == actor.id:
        return jsonify({"error": "Choose another support team member."}), 400
    target = AdminUser.query.with_for_update().filter_by(
        id=target_id,
        active=True,
    ).filter(
        AdminUser.role.in_({"owner", "admin", "support_agent"}),
        AdminUser.deleted_at.is_(None),
        AdminUser.support_knowledge_only.is_(False),
    ).first()
    if not target:
        return jsonify({"error": "That support team member is unavailable."}), 409
    presence = SupportAgentPresence.query.filter_by(admin_id=target.id).with_for_update().first()
    if target.role == "support_agent" and (
        not presence
        or presence.status != "available"
        or not presence_is_fresh(presence.heartbeat_at)
    ):
        return jsonify({"error": "Choose a team member who is currently available."}), 409
    conversation = SupportConversation.query.with_for_update().filter_by(
        public_id=public_id
    ).first_or_404()
    if not can_access_support_conversation(actor, conversation):
        abort(404)
    if (
        not conversation.escalation_requested_at
        or conversation.status == "closed"
        or (
            actor.role == "support_agent"
            and conversation.assigned_admin_id != actor.id
        )
    ):
        return jsonify({"error": "This conversation is no longer available to transfer."}), 409
    if target_id == conversation.assigned_admin_id:
        return jsonify({"error": "This conversation is already assigned to that agent."}), 409
    active_conversations = SupportConversation.query.filter_by(
        assigned_admin_id=target.id,
        status="assigned",
    ).count()
    if target.role == "support_agent" and active_conversations:
        return jsonify({"error": "That team member is already handling a conversation."}), 409

    previous_admin_id = conversation.assigned_admin_id
    now = datetime.utcnow()
    conversation.assigned_admin_id = target.id
    conversation.status = "assigned"
    conversation.updated_at = now
    if target.role == "support_agent":
        presence.status = "busy"
        presence.heartbeat_at = now
    previous_agent_status = None
    next_conversation = None
    previous_admin = db.session.get(AdminUser, previous_admin_id) if previous_admin_id else None
    if previous_admin:
        remaining = SupportConversation.query.filter_by(
            assigned_admin_id=previous_admin.id,
            status="assigned",
        ).count()
        previous_status = "busy" if remaining else "available"
        _set_agent_presence(previous_admin, previous_status, now)
        if previous_admin.id == actor.id:
            previous_agent_status = previous_status
        if previous_status == "available" and previous_admin.role == "support_agent":
            next_conversation = _claim_next_waiting_conversation(previous_admin, now)
            if next_conversation:
                if previous_admin.id == actor.id:
                    previous_agent_status = "busy"
    db.session.add(
        SupportAuditEvent(
            actor_admin_id=actor.id,
            target_admin_id=target.id,
            conversation_id=conversation.id,
            event_type="conversation_transferred",
            details=(
                f"{conversation.public_id}:{previous_admin_id or 'unassigned'}:"
                f"{target.id}:{conversation.topic}"
            )[:1000],
        )
    )
    try:
        dispatched = _dispatch_waiting_conversations(now)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_conversation_transfer_failed conversation_id=%s", conversation.id)
        return jsonify({"error": "The conversation could not be transferred."}), 503
    result = conversation_payload(conversation)
    _emit_assigned_conversation(conversation)
    for assigned_conversation in dispatched:
        _emit_assigned_conversation(assigned_conversation)
    if next_conversation:
        _emit_assigned_conversation(next_conversation)
    _broadcast_agent_presence(now)
    response = {"conversation": result}
    if previous_agent_status:
        response["agent_status"] = previous_agent_status
    if next_conversation:
        response["next_conversation"] = conversation_payload(next_conversation)
    return jsonify(response)


@support_admin_bp.post("/api/conversations/<public_id>/claim")
@login_required
def claim_conversation(public_id: str):
    admin = _require_support_admin()
    conversation = SupportConversation.query.filter_by(public_id=public_id).first_or_404()
    if not conversation.escalation_requested_at:
        return jsonify({"error": "The customer has not requested a support agent."}), 409
    if conversation.status == "assigned" and conversation.assigned_admin_id == admin.id:
        return jsonify({"conversation": conversation_payload(conversation)})
    if conversation.status != "waiting":
        return jsonify({"error": "This conversation is no longer waiting for an agent."}), 409
    if admin.role == "support_agent":
        locked_agent = AdminUser.query.with_for_update().filter_by(
            id=admin.id,
            active=True,
            role="support_agent",
        ).first()
        if not locked_agent:
            abort(403)
        presence = SupportAgentPresence.query.filter_by(admin_id=admin.id).with_for_update().first()
        if not presence or not presence_is_fresh(presence.heartbeat_at):
            return jsonify({"error": "Set your status to available before claiming a chat."}), 409
        active_conversations = SupportConversation.query.filter_by(
            assigned_admin_id=admin.id,
            status="assigned",
        ).count()
        if active_conversations:
            return jsonify({"error": "Finish your current conversation before claiming another."}), 409
        if presence.status != "available":
            return jsonify({"error": "Set your status to available before claiming a chat."}), 409
        next_waiting = SupportConversation.query.filter(
            SupportConversation.status == "waiting",
            SupportConversation.escalation_requested_at.is_not(None),
            SupportConversation.assigned_admin_id.is_(None),
        ).order_by(
            SupportConversation.escalation_requested_at.asc(),
            SupportConversation.id.asc(),
        ).first()
        if next_waiting and next_waiting.id != conversation.id:
            return jsonify({"error": "Please take the oldest customer waiting in the queue first."}), 409
    now = datetime.utcnow()
    result = db.session.execute(
        update(SupportConversation)
        .where(
            SupportConversation.id == conversation.id,
            SupportConversation.status == "waiting",
            SupportConversation.assigned_admin_id.is_(None),
            SupportConversation.escalation_requested_at.is_not(None),
        )
        .values(
            status="assigned",
            assigned_admin_id=admin.id,
            updated_at=now,
        )
    )
    if result.rowcount != 1:
        db.session.rollback()
        return jsonify({"error": "Another agent claimed this conversation first."}), 409
    if admin.role == "support_agent":
        presence.status = "busy"
        presence.heartbeat_at = now
    db.session.commit()
    conversation = db.session.get(SupportConversation, conversation.id)
    payload = conversation_payload(conversation)
    socketio.emit(
        "assigned",
        {"conversation": payload},
        to=conversation_room(conversation),
        namespace="/support",
    )
    socketio.emit(
        "queue_update",
        {"conversation_id": conversation.public_id, "status": conversation.status},
        to="support-agents",
        namespace="/support",
    )
    response = {"conversation": payload}
    if admin.role == "support_agent":
        response["agent_status"] = "busy"
    return jsonify(response)


@support_admin_bp.post("/api/conversations/<public_id>/messages")
@login_required
def admin_send_message(public_id: str):
    admin = _require_support_admin()
    conversation = SupportConversation.query.with_for_update().filter_by(
        public_id=public_id
    ).first_or_404()
    if not conversation.escalation_requested_at:
        return jsonify({"error": "The customer has not requested a support agent."}), 409
    if conversation.status == "closed":
        return jsonify({"error": "This conversation is closed."}), 409
    if (
        admin.role == "support_agent"
        and conversation.assigned_admin_id != admin.id
    ):
        return jsonify({"error": "Claim this conversation before replying."}), 409
    (
        body,
        client_message_id,
        attachment,
        attachment_error,
        _selected_faq_id,
    ) = _message_request_data()
    if attachment_error:
        return jsonify({"error": attachment_error}), 400
    if not body or len(body) > 2000:
        return jsonify({"error": "Messages must contain 1–2000 characters."}), 400
    if not _MESSAGE_ID_PATTERN.fullmatch(client_message_id):
        return jsonify({"error": "Invalid message identifier."}), 400
    try:
        UUID(client_message_id)
    except ValueError:
        return jsonify({"error": "Invalid message identifier."}), 400
    existing = SupportMessage.query.filter_by(
        conversation_id=conversation.id,
        client_message_id=client_message_id,
    ).first()
    if existing:
        if (
            existing.sender_type != "agent"
            or existing.body != body
            or not _attachment_matches(existing, attachment)
        ):
            return jsonify({"error": "Message identifier was already used."}), 409
        return jsonify({"message": message_payload(existing)}), 200
    if not allow_support_action(
        "support_agent_message",
        str(admin.id),
        limit=60,
        window_minutes=5,
    ):
        return jsonify({"error": "Please slow down before sending another reply."}), 429
    newly_assigned = conversation.status == "waiting"
    if newly_assigned:
        conversation.status = "assigned"
        conversation.assigned_admin_id = admin.id
    try:
        message, created = _store_message(
            conversation,
            body,
            client_message_id,
            sender_type="agent",
            sender_name=admin.display_name or admin.username,
            sender_admin_id=admin.id,
            attachment=attachment,
        )
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_agent_message_create_failed conversation_id=%s", conversation.id)
        return jsonify({"error": "Your reply could not be saved. Please try again."}), 503
    if not message:
        return jsonify({"error": "Message identifier was already used."}), 409
    if newly_assigned:
        socketio.emit(
            "assigned",
            {"conversation": conversation_payload(conversation)},
            to=conversation_room(conversation),
            namespace="/support",
        )
    if created:
        _emit_message(conversation, message)
    return jsonify({"message": message_payload(message)}), 201 if created else 200


@support_admin_bp.post("/api/conversations/<public_id>/close")
@login_required
def close_conversation(public_id: str):
    admin = _require_support_admin()
    conversation = SupportConversation.query.filter_by(public_id=public_id).first_or_404()
    if not conversation.escalation_requested_at:
        return jsonify({"error": "The customer has not requested a support agent."}), 409
    if (
        admin.role == "support_agent"
        and conversation.assigned_admin_id != admin.id
    ):
        return jsonify({"error": "Only the assigned agent can close this conversation."}), 403
    now = datetime.utcnow()
    agent_status = None
    next_conversation = None
    assigned_to_actor = conversation.assigned_admin_id == admin.id
    conversation.status = "closed"
    conversation.updated_at = now
    if assigned_to_actor:
        active_count = SupportConversation.query.filter_by(
            assigned_admin_id=admin.id,
            status="assigned",
        ).count()
        agent_status = "busy" if active_count else "available"
        _set_agent_presence(admin, agent_status, now)
        if agent_status == "available" and admin.role == "support_agent":
            next_conversation = _claim_next_waiting_conversation(admin, now)
            if next_conversation:
                agent_status = "busy"
    try:
        dispatched = _dispatch_waiting_conversations(now)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_conversation_close_failed conversation_id=%s", conversation.id)
        return jsonify({"error": "The conversation could not be closed. Please try again."}), 503
    payload = conversation_payload(conversation)
    socketio.emit(
        "closed",
        {"conversation": payload},
        to=conversation_room(conversation),
        namespace="/support",
    )
    socketio.emit(
        "queue_update",
        {"conversation_id": conversation.public_id, "status": "closed"},
        to="support-agents",
        namespace="/support",
    )
    for assigned_conversation in dispatched:
        _emit_assigned_conversation(assigned_conversation)
    if next_conversation:
        _emit_assigned_conversation(next_conversation)
    _broadcast_agent_presence(now)
    response = {"conversation": payload}
    if agent_status:
        response["agent_status"] = agent_status
    if next_conversation:
        response["next_conversation"] = conversation_payload(next_conversation)
    return jsonify(response)


@support_admin_bp.get("/api/presence")
@login_required
def agent_presence():
    _require_support_admin()
    now = datetime.utcnow()
    agents = SupportAgentPresence.query.all()
    return jsonify(
        {
            "agents": [
                {
                    "username": row.admin.username,
                    "status": row.status,
                    "online": (
                        row.status in {"available", "busy"}
                        and presence_is_fresh(row.heartbeat_at, now=now)
                    ),
                }
                for row in agents
            ]
        }
    )
