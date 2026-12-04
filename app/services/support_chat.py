from __future__ import annotations

import re
from datetime import datetime, timedelta

from flask import url_for
from flask_login import current_user

from app.models import (
    AdminUser,
    CustomerAccount,
    SupportAuditEvent,
    SupportConversation,
    SupportMessage,
)

SUPPORT_TOPICS = {
    "general": "General help",
    "orders": "Orders",
    "payments": "Payments",
    "delivery": "Delivery and collection",
    "returns": "Returns",
    "products": "Products",
}
PRESENCE_FRESHNESS = timedelta(seconds=75)
ORDER_REFERENCE_PROMPT = "Please enter your order reference"
PRIVATE_TRACKING_CODE_PROMPT = "Please enter your Private Tracking Code"
ORDER_DETAILS_SHARED_MARKER = "Order details for customer care:"
ORDER_CONFIRMATION_PROMPT_MARKER = "Order confirmation prompt:"
ORDER_CONFIRMATION_ACCEPTED_MARKER = "Order confirmation accepted:"
ORDER_SATISFACTION_PROMPT_MARKER = "Order satisfaction prompt:"
ORDER_SUPPORT_HANDOFF_MARKER = "Order support handoff:"
ORDER_SATISFIED_MARKER = "Order support resolved:"
_RESOLUTION_REPLIES = (
    {"label": "That answered my question", "action": "resolve"},
    {"label": "Connect me to customer care", "action": "escalate"},
)


def support_order_details_replies() -> list[dict[str, str]]:
    return [
        {"label": "Connect me to customer care", "action": "escalate"},
        {"label": "I’m satisfied", "action": "resolve"},
    ]


def _message_replies(*items: tuple[str, str]) -> list[dict[str, str]]:
    return [
        {"label": label, "message": message, "action": "reply"}
        for label, message in items
    ]


def support_order_confirmation_replies() -> list[dict[str, str]]:
    return _message_replies(
        ("Yes, this is my order", "yes"),
        ("No, this is not my order", "no"),
    )


def support_order_handoff_replies() -> list[dict[str, str]]:
    return [{"label": "Connect me to customer care", "action": "escalate"}]


def _topic_replies() -> list[dict[str, str]]:
    return _message_replies(
        ("Orders", "I need help with an order"),
        ("Payments", "I have a payment question"),
        ("Delivery", "I have a delivery question"),
        ("Returns", "I need help with a return or refund"),
        ("Products", "I have a product question"),
    )


def support_conversation_customer_name(conversation: SupportConversation) -> str:
    first_name = (conversation.customer_first_name or "").strip()
    if first_name:
        return first_name
    profile_name = (
        (conversation.account.display_name or "").strip()
        if conversation.account
        else ""
    )
    return profile_name.split(maxsplit=1)[0] if profile_name else ""


def personalize_support_greeting(answer: str, first_name: str) -> str:
    if not first_name:
        return answer
    personalized_greetings = (
        ("Hello again!", f"Hello again, {first_name}!"),
        ("Hi again!", f"Hi again, {first_name}!"),
        ("Good afternoon!", f"Good afternoon, {first_name}!"),
        ("Good morning!", f"Good morning, {first_name}!"),
        ("Good evening!", f"Good evening, {first_name}!"),
        ("Safi kabisa!", f"Safi kabisa, {first_name}!"),
        ("Hi there!", f"Hi, {first_name}!"),
        ("Niaje!", f"Niaje, {first_name}!"),
        ("Habari!", f"Habari, {first_name}!"),
        ("Sasa!", f"Sasa, {first_name}!"),
        ("Hello!", f"Hello, {first_name}!"),
        ("Hey!", f"Hey, {first_name}!"),
        ("Poa!", f"Poa, {first_name}!"),
    )
    for greeting, personalized in personalized_greetings:
        if answer.startswith(greeting):
            return personalized + answer[len(greeting):]
    return answer


def support_bot_opening(
    topic: str,
    first_name: str,
    first_message: str,
    *,
    conversation: SupportConversation | None = None,
    current_message_id: int | None = None,
) -> dict:
    from app.services.support_bot_knowledge import answer_support_question

    answer, replies = answer_support_question(
        topic,
        first_message,
        conversation=conversation,
        current_message_id=current_message_id,
    )
    starts_with_welcome = answer.startswith(
        (
            "Hello!",
            "Hi there!",
            "Hey!",
            "Good morning!",
            "Good afternoon!",
            "Good evening!",
            "Sasa!",
            "Habari!",
            "Niaje!",
            "Poa!",
            "Safi kabisa!",
            "Hello again!",
            "Hi again!",
        )
    )
    identifies_assistant = any(
        phrase in answer.casefold()
        for phrase in (
            "fitystores virtual assistant",
            "fitystores assistant",
            "automated assistant",
        )
    )
    customer_name = (
        first_name.strip()
        or (
            support_conversation_customer_name(conversation)
            if conversation
            else ""
        )
    )
    if starts_with_welcome:
        body = personalize_support_greeting(answer, customer_name)
    elif customer_name and customer_name.casefold() in answer.casefold():
        body = answer
    elif identifies_assistant and customer_name:
        body = f"Hi {customer_name}, {answer}"
    elif identifies_assistant:
        body = answer
    else:
        body = (
            f"Hi {customer_name}, I’m the FityStores virtual assistant. {answer}"
            if customer_name
            else f"I’m the FityStores virtual assistant. {answer}"
        )
    return {
        "body": body,
        "quick_replies": replies,
    }


def support_order_detail_step(bot_message: str) -> str | None:
    text = (bot_message or "").casefold()
    if PRIVATE_TRACKING_CODE_PROMPT.casefold() in text:
        return "tracking_token"
    if ORDER_REFERENCE_PROMPT.casefold() in text:
        return "reference"
    return None


def support_order_detail_prompt(step: str) -> str:
    if step == "reference":
        return (
            f"{ORDER_REFERENCE_PROMPT}. You can find it in your order confirmation email "
            "or text, or in your FityStores account under Orders. It usually starts "
            "with FITYSTORES-."
        )
    return (
        f"{PRIVATE_TRACKING_CODE_PROMPT}. You can find it on your order confirmation "
        "page or in the confirmation email."
    )


def support_order_detail_guidance(step: str) -> str:
    if step == "reference":
        return (
            "No worries. Your order reference is in the order confirmation email or text, "
            "or under Orders in your FityStores account. It usually starts with "
            "FITYSTORES-. Please enter your order reference when you find it."
        )
    return (
        "No worries. The Private Tracking Code is shown on your order confirmation page. "
        "If you have the confirmation email, open its “View order status” link; the code "
        "is the value after tracking_token= in the address bar. Please enter your Private "
        "Tracking Code only, not the full link."
    )


def support_order_details_help_requested(message: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", " ", (message or "").casefold()).strip()
    help_phrases = (
        "i dont know",
        "i don t know",
        "i do not know",
        "dont know",
        "don t know",
        "do not know",
        "i dont understand",
        "i don t understand",
        "i do not understand",
        "dont understand",
        "don t understand",
        "do not understand",
        "where do i get",
        "where can i find",
        "where do i find",
        "where is it",
        "what is it",
        "not sure",
        "cant find",
        "can t find",
        "cannot find",
        "explain again",
        "say that differently",
        "say that another way",
        "repeat that",
        "repeat what you said",
        "repeat",
        "tell me again",
        "can you clarify",
        "please clarify",
        "help",
        "confused",
    )
    return any(phrase in normalized for phrase in help_phrases)


def support_bot_reply(topic: str, message: str) -> tuple[str, list[dict[str, str]]]:
    text = " ".join((message or "").lower().split())
    normalized_text = re.sub(r"[^a-z0-9]+", " ", text).strip()
    if topic == "general":
        if any(word in text for word in ("order", "tracking", "track")):
            topic = "orders"
        elif any(word in text for word in ("payment", "paid", "mpesa", "m-pesa")):
            topic = "payments"
        elif any(word in text for word in ("delivery", "deliver", "shipping")):
            topic = "delivery"
        elif any(word in text for word in ("return", "refund", "warranty")):
            topic = "returns"
        elif any(word in text for word in ("product", "stock", "available")):
            topic = "products"
        else:
            return "Choose a topic and I’ll guide you through the next steps.", (
                _topic_replies()
                + [{"label": item["label"], "action": item["action"]} for item in _RESOLUTION_REPLIES]
            )

    if topic == "orders":
        if any(word in text for word in ("place an order", "new order", "how to order", "buy")):
            answer = (
                "To place an order, browse the shop, add your items to the cart, and continue "
                "to checkout. The checkout page shows the available payment and delivery choices."
            )
            return answer, list(_RESOLUTION_REPLIES)
        if any(
            phrase in normalized_text
            for phrase in (
                "already placed an order",
                "placed an order",
                "already ordered",
                "existing order",
                "i ordered",
                "yes i have an existing order",
            )
        ) or normalized_text == "yes":
            return support_order_detail_prompt("reference"), []
        if any(
            word in text
            for word in (
                "track",
                "tracking",
                "where is",
                "order status",
                "arrive",
                "late",
                "delayed",
            )
        ):
            return support_order_detail_prompt("reference"), []
        if any(word in text for word in ("confirm", "confirmation", "receipt", "email")):
            answer = (
                "Check Orders in your account for the order details, and check your inbox or "
                "spam folder for an email. If you still cannot find it, share the order number "
                "and customer care can verify it."
            )
            return answer, list(_RESOLUTION_REPLIES)
        if any(word in text for word in ("payment", "paid", "mpesa", "m-pesa", "transaction")):
            return _payment_guidance()
        if any(word in text for word in ("deliver", "delivery", "collect", "collection")):
            return _delivery_guidance()
        if any(word in text for word in ("cancel", "cancellation")):
            return (
                "Send the order number here. Customer care can check whether the order can "
                "still be cancelled.",
                list(_RESOLUTION_REPLIES),
            )
        if any(word in text for word in ("return", "refund", "warranty")):
            return (
                "Share your order number and the item you need help with. Customer care will "
                "confirm the available return or refund steps.",
                list(_RESOLUTION_REPLIES),
            )
        if text in {"no", "no, help me place an order", "i need help placing an order"}:
            return support_bot_reply(topic, "I need help placing an order")
        if any(word in text for word in ("something else", "another order question", "other order")):
            return (
                "Tell me what happened with your order. You can include the order number, "
                "but never share a payment PIN or account password.",
                list(_RESOLUTION_REPLIES),
            )
        return (
            "Is this about an order you have already placed?",
            _message_replies(
                ("Yes, an existing order", "Yes, I have an existing order"),
                ("No, help me shop", "No, help me place an order"),
            ) + [{"label": item["label"], "action": item["action"]} for item in _RESOLUTION_REPLIES],
        )

    if topic == "payments":
        if any(word in text for word in ("method", "how do i pay", "payment option", "ways to pay")):
            return (
                "The payment methods available for your items are shown during checkout. "
                "Choose one there before placing the order.",
                list(_RESOLUTION_REPLIES),
            )
        return _payment_guidance()

    if topic == "delivery":
        if any(word in text for word in ("option", "how much", "delivery choice", "collect")):
            return (
                "Available delivery and collection choices are shown at checkout for your "
                "order. Select the option that works for you before confirming.",
                list(_RESOLUTION_REPLIES),
            )
        return _delivery_guidance()

    if topic == "returns":
        return (
            "Share your order number and the item you need help with. Customer care will "
            "check the order and confirm the next steps for a return or refund.",
            list(_RESOLUTION_REPLIES),
        )

    if topic == "products":
        return (
            "Open the product page to see its current details and availability. If you still "
            "need help, send the product name or link and customer care can check it.",
            list(_RESOLUTION_REPLIES),
        )

    return (
        "Tell me a little more about what you need, or choose another support topic.",
        _topic_replies() + [{"label": item["label"], "action": item["action"]} for item in _RESOLUTION_REPLIES],
    )


def _payment_guidance() -> tuple[str, list[dict[str, str]]]:
    return (
        "If you have already paid, check Orders in your account for the latest status. "
        "Never share a PIN, password, or one-time verification code in chat.",
        list(_RESOLUTION_REPLIES),
    )


def _delivery_guidance() -> tuple[str, list[dict[str, str]]]:
    return (
        "For an existing order, check its latest status in Orders in your account. If the "
        "status looks out of date, send the order number and customer care can follow up.",
        list(_RESOLUTION_REPLIES),
    )


def current_customer() -> CustomerAccount | None:
    if not current_user.is_authenticated:
        return None
    user = current_user._get_current_object()
    return user if isinstance(user, CustomerAccount) and user.active else None


def current_admin() -> AdminUser | None:
    if not current_user.is_authenticated:
        return None
    user = current_user._get_current_object()
    return user if isinstance(user, AdminUser) and user.active else None


def owns_conversation(conversation: SupportConversation) -> bool:
    customer = current_customer()
    return bool(customer and conversation.account_id == customer.id)


def can_access_support_conversation(
    admin: AdminUser | None,
    conversation: SupportConversation,
) -> bool:
    if not admin or not admin.active:
        return False
    if admin.role in {"owner", "admin"}:
        return True
    return admin.role == "support_agent" and not admin.support_knowledge_only


def conversation_room(conversation: SupportConversation) -> str:
    return f"support-conversation:{conversation.id}"


def conversation_payload(conversation: SupportConversation) -> dict:
    payload = {
        "id": conversation.public_id,
        "topic": conversation.topic,
        "status": conversation.status,
        "assigned": (
            (
                conversation.assigned_admin.display_name
                or conversation.assigned_admin.username
            )
            if conversation.assigned_admin
            else None
        ),
        "assigned_agent": (
            {
                "name": (
                    conversation.assigned_admin.display_name
                    or conversation.assigned_admin.username
                ),
                "profile_image_url": conversation.assigned_admin.profile_image_url,
            }
            if conversation.assigned_admin
            else None
        ),
        "notification_status": conversation.notification_status,
        "escalation_requested": conversation.escalation_requested_at is not None,
        "escalation_requested_at": (
            conversation.escalation_requested_at.isoformat() + "Z"
            if conversation.escalation_requested_at
            else None
        ),
        "customer_rating": conversation.customer_rating,
        "customer_rated_at": (
            conversation.customer_rated_at.isoformat() + "Z"
            if conversation.customer_rated_at
            else None
        ),
        "created_at": conversation.created_at.isoformat() + "Z",
        "last_message_at": conversation.last_message_at.isoformat() + "Z",
    }
    latest_transfer = (
        SupportAuditEvent.query.filter_by(
            conversation_id=conversation.id,
            event_type="conversation_transferred",
        )
        .order_by(SupportAuditEvent.id.desc())
        .first()
    )
    if latest_transfer:
        actor = latest_transfer.actor_admin
        target = latest_transfer.target_admin
        payload["transfer"] = {
            "actor_name": (
                (actor.display_name or actor.username)
                if actor
                else "A support teammate"
            ),
            "target_name": (
                (target.display_name or target.username)
                if target
                else "A support teammate"
            ),
            "target_admin_id": latest_transfer.target_admin_id,
            "topic": conversation.topic,
            "topic_label": SUPPORT_TOPICS.get(conversation.topic, "General help"),
            "created_at": latest_transfer.created_at.isoformat() + "Z",
        }
    if current_admin():
        payload["assigned_admin_id"] = conversation.assigned_admin_id
    return payload


def message_payload(message: SupportMessage) -> dict:
    attachment = message.attachment
    return {
        "id": message.id,
        "conversation_id": message.conversation.public_id,
        "sender_type": message.sender_type,
        "sender_name": message.sender_name,
        "is_human_agent": message.sender_admin_id is not None,
        "body": message.body,
        "client_message_id": message.client_message_id,
        "created_at": message.created_at.isoformat() + "Z",
        "attachment": (
            {
                "id": attachment.id,
                "filename": attachment.filename,
                "size_bytes": attachment.size_bytes,
                "content_type": attachment.content_type,
                "url": url_for(
                    "support.download_attachment",
                    public_id=message.conversation.public_id,
                    attachment_id=attachment.id,
                ),
                "preview_url": (
                    url_for(
                        (
                            "support.preview_document_attachment"
                            if attachment.content_type in {
                                "application/pdf",
                                "text/plain",
                                "text/csv",
                            }
                            else "support.preview_attachment"
                        ),
                        public_id=message.conversation.public_id,
                        attachment_id=attachment.id,
                    )
                    if attachment.content_type.startswith("image/")
                    or attachment.content_type in {
                        "application/pdf",
                        "text/plain",
                        "text/csv",
                    }
                    else None
                ),
            }
            if attachment
            else None
        ),
    }


def allow_support_action(action: str, identity: str, *, limit: int, window_minutes: int) -> bool:
    from app.customer.routes import _rate_allowed

    return _rate_allowed(
        action,
        identity,
        limit=limit,
        window_minutes=window_minutes,
    )


def presence_is_fresh(heartbeat_at: datetime | None, *, now: datetime | None = None) -> bool:
    if heartbeat_at is None:
        return False
    now = now or datetime.utcnow()
    return now - heartbeat_at <= PRESENCE_FRESHNESS
