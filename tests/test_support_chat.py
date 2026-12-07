from __future__ import annotations

import csv
import re
from io import BytesIO, StringIO
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db
from app.models import AdminUser, CustomerAccount, ShopSettings
from config import TestConfig


@pytest.fixture()
def support_app(monkeypatch):
    app = create_app(TestConfig)
    app.config["SERVER_NAME"] = "localhost"
    app.config.update(
        SUPPORT_EMAIL="oxygenvessels@gmail.com",
        PUBLIC_BASE_URL="https://render.example.test",
        MAIL_FROM_ADDRESS="orders@fitystore.top",
        MAIL_FROM_VERIFIED=True,
    )
    import app.support.routes as support_routes
    monkeypatch.setattr(support_routes.socketio, "start_background_task", lambda *_args: None)
    with app.app_context():
        db.create_all()
        db.session.add_all(
            [
                ShopSettings(
                    shop_name="FITY",
                    tagline="Fits poa.",
                    whatsapp_number="254700000000",
                ),
                AdminUser(
                    username="support-owner",
                    password_hash=generate_password_hash("test-password"),
                ),
            ]
        )
        db.session.commit()
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def support_client(support_app):
    return support_app.test_client()


def _sign_in(client, user_id):
    with client.session_transaction() as browser_session:
        browser_session["_user_id"] = user_id
        browser_session["_fresh"] = True


_SUPPORT_FAQ_CSV_FIELDS = (
    "title",
    "topic",
    "question",
    "variations",
    "keywords",
    "answer",
    "language",
    "priority",
    "action",
)


def _support_faq_csv_text(rows):
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=_SUPPORT_FAQ_CSV_FIELDS)
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def _support_faq_csv_row(question, *, topic="general", answer="CSV supplied answer.", **overrides):
    row = {
        "title": question[:240],
        "topic": topic,
        "question": question,
        "variations": "",
        "keywords": "",
        "answer": answer,
        "language": "en",
        "priority": "0",
        "action": "answer_only",
    }
    row.update(overrides)
    return row


def _support_faq_import_token(response):
    match = re.search(
        r'name="import_token" value="([^"]+)"',
        response.get_data(as_text=True),
    )
    assert match, "preview should include a signed import confirmation token"
    return match.group(1)


def _sign_in_customer(client, app, email="customer@example.test", display_name="Account Holder"):
    with app.app_context():
        account = CustomerAccount(
            email=email,
            display_name=display_name,
            email_verified_at=datetime.utcnow(),
        )
        db.session.add(account)
        db.session.commit()
        customer_id = account.get_id()
    _sign_in(client, customer_id)
    return customer_id


def _start_chat(client, *, topic="orders", first_name="Amina", last_name="Wanjiku",
                body="Where is my order?", client_message_id=None):
    return client.post(
        "/support/conversations",
        json={
            "topic": topic,
            "first_name": first_name,
            "last_name": last_name,
            "body": body,
            "client_message_id": client_message_id or str(uuid4()),
        },
    )


def _reply_to_chat(client, conversation_id, body, client_message_id=None):
    return client.post(
        f"/support/conversations/{conversation_id}/messages",
        json={
            "body": body,
            "client_message_id": client_message_id or str(uuid4()),
        },
    )


def _seed_active_support_faqs(app, entries):
    from app.models import SupportBotFAQ
    from app.services.support_bot_engine import invalidate_knowledge_cache

    with app.app_context():
        faqs = [
            SupportBotFAQ(
                title=entry["title"],
                topic=entry.get("topic", "general"),
                question=entry["question"],
                variations=entry.get("variations", ""),
                keywords=entry.get("keywords", ""),
                answer=entry["answer"],
                language="en",
                status="active",
                active=True,
                action_type=entry.get("action_type", "answer_only"),
            )
            for entry in entries
        ]
        db.session.add_all(faqs)
        db.session.commit()
        faq_ids = {faq.question: faq.id for faq in faqs}
        invalidate_knowledge_cache()
    return faq_ids


def _image_bytes(image_format="PNG", size=(2, 2)):
    from PIL import Image

    image = Image.new("RGB", size, color=(190, 25, 40))
    data = BytesIO()
    image.save(data, format=image_format)
    return data.getvalue()


def test_chat_is_unavailable_to_guests_and_requires_verified_account(support_app):
    guest = support_app.test_client()

    assert guest.get("/support/conversations").status_code == 401
    assert guest.post("/support/conversations", json={"topic": "orders"}).status_code == 401
    assert guest.post("/support/conversations/not-a-real-chat/leave").status_code == 401


def test_customer_chat_collects_names_and_first_message_only_for_chat(support_app):
    from app.models import SupportConversation, SupportMessage

    customer = support_app.test_client()
    customer_id = _sign_in_customer(customer, support_app)
    other_customer = support_app.test_client()
    _sign_in_customer(other_customer, support_app, email="other@example.test")

    started = _start_chat(customer)
    assert started.status_code == 201
    conversation_id = started.json["conversation"]["id"]
    assert started.json["message"]["body"] == "Where is my order?"
    assert started.json["message"]["sender_name"] == "Amina Wanjiku"
    assert started.json["bot_message"]["sender_name"] == "FityStores Assistant"
    assert "Hi Amina" in started.json["bot_message"]["body"]
    assert "Please enter your order reference" in started.json["bot_message"]["body"]
    assert started.json["quick_replies"] == []

    history = customer.get(f"/support/conversations/{conversation_id}/messages")
    assert history.status_code == 200
    assert [message["body"] for message in history.json["messages"]] == [
        "Where is my order?",
        started.json["bot_message"]["body"],
    ]
    assert other_customer.get(
        f"/support/conversations/{conversation_id}/messages"
    ).status_code == 404

    with support_app.app_context():
        conversation = SupportConversation.query.filter_by(public_id=conversation_id).one()
        account = db.session.get(CustomerAccount, int(customer_id.split(":", 1)[1]))
        assert conversation.account_id == account.id
        assert conversation.guest_token_hash is None
        assert (conversation.customer_first_name, conversation.customer_last_name) == (
            "Amina", "Wanjiku"
        )
        assert account.display_name == "Account Holder"
        assert SupportMessage.query.filter_by(
            conversation_id=conversation.id, sender_type="customer"
        ).count() == 1
        assert SupportMessage.query.filter_by(
            conversation_id=conversation.id,
            sender_name="FityStores Assistant",
        ).count() == 1


def test_support_quick_replies_only_show_topics_for_explicit_general_help(support_app):
    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    started = _start_chat(client, topic="general", body="Hello")
    conversation_id = started.json["conversation"]["id"]
    assert started.json["quick_replies"] == []

    help_reply = _reply_to_chat(client, conversation_id, "Hi, I need help.")
    assert "I can help with products and availability" in help_reply.json["bot_message"]["body"]
    assert [reply["label"] for reply in help_reply.json["quick_replies"]] == [
        "Products",
        "Orders",
        "Payments",
        "Delivery",
        "Returns",
    ]

    normal_reply = _reply_to_chat(
        client,
        conversation_id,
        "How do I reset my password?",
    )
    assert "reset your password" in normal_reply.json["bot_message"]["body"]
    assert normal_reply.json["quick_replies"] == []


def test_customer_declining_human_handover_does_not_escalate(support_app):
    client = support_app.test_client()
    _sign_in_customer(client, support_app)

    started = _start_chat(
        client,
        topic="general",
        body="I don't need a human",
    )

    assert started.status_code == 201
    assert started.json["connect_to_agent"] is False
    assert started.json["conversation"]["escalation_requested"] is False
    assert "Amina" in started.json["bot_message"]["body"]
    assert "glad i could help" in started.json["bot_message"]["body"].lower()


@pytest.mark.parametrize(
    "cancellation",
    (
        "I don't need a human",
        "Stop looking for a human",
        "Stop connecting me",
        "I don't want to speak to anyone",
        "Don't send anyone",
        "I would rather continue with you",
        "I changed my mind, let me handle this myself",
    ),
)
def test_customer_can_cancel_pending_agent_search_by_message(support_app, cancellation):
    import app.support.routes as support_routes
    from app.models import SupportAgentPresence

    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    started = _start_chat(client, topic="general", body="Hello")
    conversation_id = started.json["conversation"]["id"]
    queued = client.post(f"/support/conversations/{conversation_id}/escalate")
    assert queued.status_code == 201
    assert queued.json["conversation"]["escalation_requested"] is True

    cancelled = _reply_to_chat(client, conversation_id, cancellation)

    assert cancelled.status_code == 201
    assert cancelled.json["conversation"]["escalation_requested"] is False
    assert cancelled.json["conversation"]["status"] == "waiting"
    assert "Amina" in cancelled.json["bot_message"]["body"]
    assert "connect you to an agent" in cancelled.json["bot_message"]["body"].lower()
    reassurance = client.post(
        f"/support/conversations/{conversation_id}/reassurance"
    )
    assert reassurance.status_code == 200
    assert reassurance.json["active"] is False
    with support_app.app_context():
        agent = AdminUser(
            username="cancelled-queue-agent",
            email="cancelled-queue-agent@example.test",
            password_hash=generate_password_hash("test-password"),
            role="support_agent",
            active=True,
            email_verified_at=datetime.utcnow(),
        )
        db.session.add(agent)
        db.session.flush()
        db.session.add(
            SupportAgentPresence(
                admin_id=agent.id,
                status="available",
                heartbeat_at=datetime.utcnow(),
            )
        )
        db.session.commit()

        assert support_routes._dispatch_waiting_conversations(datetime.utcnow()) == []


def test_waiting_frustration_is_acknowledged_without_cancelling_agent_search(support_app):
    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    started = _start_chat(client, topic="general", body="Hello")
    conversation_id = started.json["conversation"]["id"]
    queued = client.post(f"/support/conversations/{conversation_id}/escalate")
    assert queued.status_code == 201
    escalation_started_at = queued.json["conversation"]["escalation_requested_at"]

    response = _reply_to_chat(
        client,
        conversation_id,
        "You are taking long",
    )

    assert response.status_code == 201
    assert response.json["conversation"]["escalation_requested"] is True
    assert response.json["conversation"]["escalation_requested_at"] == escalation_started_at
    assert "Amina" in response.json["bot_message"]["body"]
    assert "sorry" in response.json["bot_message"]["body"].lower()
    assert "patience" in response.json["bot_message"]["body"].lower()


def test_handover_messages_fall_back_to_customer_profile_name(support_app):
    from app.models import SupportConversation

    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    started = _start_chat(client, topic="general", body="Hello")
    conversation_id = started.json["conversation"]["id"]
    with support_app.app_context():
        conversation = SupportConversation.query.filter_by(
            public_id=conversation_id
        ).one()
        conversation.customer_first_name = ""
        conversation.customer_last_name = ""
        db.session.commit()

    queued = client.post(f"/support/conversations/{conversation_id}/escalate")

    assert queued.status_code == 201
    assert "Account" in queued.json["bot_message"]["body"]


def test_customer_chat_is_linked_to_account_and_not_exposed_to_guests(support_app):
    customer = support_app.test_client()
    guest = support_app.test_client()
    _sign_in_customer(customer, support_app)

    response = _start_chat(customer, topic="products", body="Is this available?")
    assert response.status_code == 201
    conversation_id = response.json["conversation"]["id"]

    assert customer.get(f"/support/conversations/{conversation_id}/messages").status_code == 200
    assert guest.get(f"/support/conversations/{conversation_id}/messages").status_code == 404


def test_retried_customer_message_is_idempotent(support_app):
    from app.models import SupportBotUnknownQuestion, SupportConversation, SupportMessage

    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    client_message_id = str(uuid4())
    payload = {
        "topic": "general",
        "first_name": "Amina",
        "last_name": "Wanjiku",
        "body": "Do you sponsor community events?",
        "client_message_id": client_message_id,
    }
    conversation = client.post("/support/conversations", json=payload)
    conversation_id = conversation.json["conversation"]["id"]
    first = client.post("/support/conversations", json=payload)
    retry = client.post("/support/conversations", json=payload)

    assert conversation.status_code == 201
    assert first.status_code == 200
    assert retry.status_code == 200
    assert first.json["bot_message"]["body"] == conversation.json["bot_message"]["body"]
    assert retry.json["bot_message"]["body"] == conversation.json["bot_message"]["body"]
    with support_app.app_context():
        conversation_row = SupportConversation.query.filter_by(public_id=conversation_id).one()
        assert SupportMessage.query.filter_by(
            conversation_id=conversation_row.id,
            sender_type="customer",
        ).count() == 1
        assert SupportMessage.query.filter_by(
            conversation_id=conversation_row.id,
            sender_name="FityStores Assistant",
        ).count() == 1
        assert SupportBotUnknownQuestion.query.one().occurrences == 1


def test_first_customer_message_queues_email_without_blocking_bot_reply(support_app, monkeypatch):
    from app.models import EmailMessage
    from app.services import customer_mail
    from flask import current_app
    import app.support.routes as support_routes

    delivered = {}
    scheduled = []

    def capture_delivery(recipient, subject, html_body, text_body):
        delivered.update(
            recipient=recipient,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            from_address=current_app.config["MAIL_FROM_ADDRESS"],
        )
        return "test-support-notice"

    monkeypatch.setattr(customer_mail, "_send_brevo", capture_delivery)
    monkeypatch.setattr(
        support_routes.socketio,
        "start_background_task",
        lambda target, *args: scheduled.append((target, args)),
    )

    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    created = _start_chat(client, topic="orders", body="My order is <delayed>.")
    conversation_id = created.json["conversation"]["id"]
    assert created.status_code == 201
    assert created.json["bot_message"]["sender_name"] == "FityStores Assistant"
    assert "Please enter your order reference" in created.json["bot_message"]["body"]
    with support_app.app_context():
        notice = EmailMessage.query.filter_by(
            idempotency_key=f"support_request:{conversation_id}"
        ).one()
        assert notice.recipient == "oxygenvessels@gmail.com"
        assert notice.kind == "support_request"
        assert notice.status == "queued"
    assert not delivered
    assert len(scheduled) == 1

    dispatch, args = scheduled[0]
    dispatch(*args)

    with support_app.app_context():
        notice = EmailMessage.query.filter_by(
            idempotency_key=f"support_request:{conversation_id}"
        ).one()
        assert notice.status == "sent"
    assert delivered["recipient"] == "oxygenvessels@gmail.com"
    assert delivered["from_address"] == "orders@fitystore.top"
    assert (
        "https://render.example.test/admin/support/?conversation=" + conversation_id
        in delivered["text_body"]
    )
    assert "My order is &lt;delayed&gt;." in delivered["html_body"]
    assert "Amina Wanjiku" in delivered["text_body"]


def test_customer_gets_topic_specific_bot_answers_and_can_escalate(support_app):
    from app.models import (
        Category,
        EmailMessage,
        Order,
        OrderItem,
        Product,
        ProductImage,
        SupportConversation,
        SupportMessage,
    )

    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    order_reference = "FITYSTORES-260501-ABC123"
    tracking_code = "private_tracking_code_123456789"
    with support_app.app_context():
        category = Category(name="Footwear", slug="support-order-footwear")
        product = Product(
            name="Daily Runner",
            slug="support-order-daily-runner",
            category=category,
            description="<p>Lightweight <strong>running shoes</strong> for daily training.</p>",
            price_cents=4500,
            stock_quantity=3,
        )
        product.images.append(
            ProductImage(
                filename="sample-ankle-socks.svg",
                alt_text="Daily Runner shoes",
                is_primary=True,
            )
        )
        order = Order(
            reference=order_reference,
            tracking_token=tracking_code,
            fulfilment_method="Collection",
            status="Preparing order",
            payment_status="Paid",
        )
        order.items.append(
            OrderItem(
                product=product,
                product_name=product.name,
                variant_label="Black · Size 8",
                quantity=2,
                price_cents=4500,
                subtotal_cents=9000,
            )
        )
        db.session.add(order)
        db.session.commit()

    started = _start_chat(client, topic="orders", body="I already placed an order.")
    conversation_id = started.json["conversation"]["id"]
    assert "Please enter your order reference." in started.json["bot_message"]["body"]

    reference_help = client.post(
        f"/support/conversations/{conversation_id}/messages",
        json={
            "body": "I don't know where to find it",
            "client_message_id": str(uuid4()),
        },
    )
    assert reference_help.status_code == 201
    assert "order confirmation email or text" in reference_help.json["bot_message"]["body"]
    assert "Please enter your order reference" in reference_help.json["bot_message"]["body"]

    reference = client.post(
        f"/support/conversations/{conversation_id}/messages",
        json={"body": order_reference, "client_message_id": str(uuid4())},
    )
    assert reference.status_code == 201
    assert "Please enter your Private Tracking Code." in reference.json["bot_message"]["body"]

    tracking_help = client.post(
        f"/support/conversations/{conversation_id}/messages",
        json={
            "body": "I don't understand where that is",
            "client_message_id": str(uuid4()),
        },
    )
    assert tracking_help.status_code == 201
    assert "confirmation page" in tracking_help.json["bot_message"]["body"]
    assert "Please enter your Private Tracking Code" in tracking_help.json["bot_message"]["body"]

    invalid_code = client.post(
        f"/support/conversations/{conversation_id}/messages",
        json={"body": "incorrect_tracking_code", "client_message_id": str(uuid4())},
    )
    assert invalid_code.status_code == 201
    assert invalid_code.json["connect_to_agent"] is False
    assert "couldn’t verify those details together" in invalid_code.json["bot_message"]["body"]
    assert "Please enter your order reference" in invalid_code.json["bot_message"]["body"]

    retry_reference = client.post(
        f"/support/conversations/{conversation_id}/messages",
        json={"body": order_reference, "client_message_id": str(uuid4())},
    )
    assert retry_reference.status_code == 201
    assert "Please enter your Private Tracking Code" in retry_reference.json["bot_message"]["body"]

    tracking_message_id = str(uuid4())
    verified = client.post(
        f"/support/conversations/{conversation_id}/messages",
        json={"body": tracking_code, "client_message_id": tracking_message_id},
    )
    assert verified.status_code == 201
    assert verified.json["connect_to_agent"] is False
    assert f"Order Reference: {order_reference}" in verified.json["bot_message"]["body"]
    assert f"Private Tracking Code: {tracking_code}" in verified.json["bot_message"]["body"]
    assert "connecting you now" not in verified.json["bot_message"]["body"].lower()
    assert verified.json["quick_replies"] == [
        {"label": "Yes, this is my order", "message": "yes", "action": "reply"},
        {"label": "No, this is not my order", "message": "no", "action": "reply"},
    ]
    order_details = verified.json["bot_message"]["order_details"]
    assert order_details["reference"] == order_reference
    assert order_details["status"] == "Preparing order"
    assert order_details["payment_status"] == "Paid"
    assert any(
        step["label"] == "Preparing order" and step["state"] == "current"
        for step in order_details["progress"]
    )
    assert len(order_details["items"]) == 1
    order_item = order_details["items"][0]
    assert order_item["name"] == "Daily Runner"
    assert order_item["variant"] == "Black · Size 8"
    assert order_item["quantity"] == 2
    assert order_item["description"] == "Lightweight running shoes for daily training."
    assert order_item["image_url"].endswith("/static/uploads/sample-ankle-socks.svg")
    assert order_item["image_alt"] == "Daily Runner shoes"

    history = client.get(
        f"/support/conversations/{conversation_id}/messages?after=0"
    )
    assert history.status_code == 200
    historic_verified = next(
        item
        for item in history.json["messages"]
        if item["body"] == verified.json["bot_message"]["body"]
    )
    assert historic_verified["order_details"] == order_details

    retry = client.post(
        f"/support/conversations/{conversation_id}/messages",
        json={"body": tracking_code, "client_message_id": tracking_message_id},
    )
    assert retry.status_code == 200
    assert retry.json["connect_to_agent"] is False
    assert retry.json["bot_message"]["body"] == verified.json["bot_message"]["body"]
    assert retry.json["quick_replies"] == verified.json["quick_replies"]

    admin = support_app.test_client()
    _sign_in(admin, "1")
    agent_messages = admin.get(
        f"/admin/support/api/conversations/{conversation_id}/messages?after=0"
    )
    assert agent_messages.status_code == 200
    assert any(
        f"Order Reference: {order_reference}" in item["body"]
        and f"Private Tracking Code: {tracking_code}" in item["body"]
        for item in agent_messages.json["messages"]
    )
    inbox_response = admin.get("/admin/support/api/conversations")
    assert inbox_response.headers["Cache-Control"] == "private, no-store"
    waiting = inbox_response.json["conversations"]
    assert len(waiting) == 1
    assert waiting[0]["escalation_requested"] is False
    not_escalated = admin.post(f"/admin/support/api/conversations/{conversation_id}/claim")
    assert not_escalated.status_code == 409
    cannot_close = admin.post(f"/admin/support/api/conversations/{conversation_id}/close")
    assert cannot_close.status_code == 409

    escalated = client.post(f"/support/conversations/{conversation_id}/escalate")
    assert escalated.status_code == 201
    assert escalated.json["conversation"]["escalation_requested"] is True
    assert escalated.json["conversation"]["escalation_requested_at"]
    assert "customer care queue" in escalated.json["bot_message"]["body"].lower()
    with support_app.app_context():
        conversation = SupportConversation.query.filter_by(public_id=conversation_id).one()
        assert conversation.escalation_requested_at is not None
        assert SupportMessage.query.filter_by(
            conversation_id=conversation.id,
            sender_name="FityStores Assistant",
        ).count() >= 3
        assert EmailMessage.query.filter_by(kind="support_request").count() == 1
    assert len(admin.get("/admin/support/api/conversations").json["conversations"]) == 1


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("yes", True),
        ("y", True),
        ("ys", True),
        ("es", True),
        ("no", False),
        ("n", False),
        ("nope", False),
        ("I don't think", False),
        ("I don't", False),
        ("not sure", None),
    ],
)
def test_order_confirmation_recognizes_short_customer_answers(reply, expected):
    from app.support.routes import _order_decision

    assert _order_decision(reply) is expected


def test_customer_confirms_order_then_rates_satisfaction(support_app):
    from app.models import Order

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    order_reference = "FITYSTORES-260502-YES123"
    tracking_code = "customer_confirmed_order_code"
    with support_app.app_context():
        db.session.add(
            Order(
                reference=order_reference,
                tracking_token=tracking_code,
                fulfilment_method="Collection",
            )
        )
        db.session.commit()

    conversation_id = _start_chat(
        customer,
        body="I already placed an order.",
    ).json["conversation"]["id"]
    reference = customer.post(
        f"/support/conversations/{conversation_id}/messages",
        json={"body": order_reference, "client_message_id": str(uuid4())},
    )
    assert "Private Tracking Code" in reference.json["bot_message"]["body"]
    verified = customer.post(
        f"/support/conversations/{conversation_id}/messages",
        json={"body": tracking_code, "client_message_id": str(uuid4())},
    )
    assert verified.json["connect_to_agent"] is False
    assert verified.json["quick_replies"][0]["message"] == "yes"

    confirmation_id = str(uuid4())
    confirmed = customer.post(
        f"/support/conversations/{conversation_id}/messages",
        json={"body": "ys", "client_message_id": confirmation_id},
    )
    assert confirmed.status_code == 201
    assert "Are you satisfied with this order update" in confirmed.json["bot_message"]["body"]
    assert confirmed.json["quick_replies"] == [
        {"label": "Connect me to customer care", "action": "escalate"},
        {"label": "I’m satisfied", "action": "resolve"},
    ]
    retry = customer.post(
        f"/support/conversations/{conversation_id}/messages",
        json={"body": "ys", "client_message_id": confirmation_id},
    )
    assert retry.status_code == 200
    assert retry.json["bot_message"]["body"] == confirmed.json["bot_message"]["body"]

    satisfied = customer.post(
        f"/support/conversations/{conversation_id}/messages",
        json={"body": "es", "client_message_id": str(uuid4())},
    )
    assert satisfied.status_code == 201
    assert satisfied.json["conversation"]["status"] == "closed"
    assert "rate your support experience" in satisfied.json["bot_message"]["body"].lower()

    rating = customer.post(
        f"/support/conversations/{conversation_id}/rating",
        json={"rating": 5},
    )
    assert rating.status_code == 201
    assert rating.json["rating"] == 5


def test_customer_rejecting_order_confirmation_is_connected_to_care(support_app):
    from app.models import Order, SupportConversation, SupportMessage

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    order_reference = "FITYSTORES-260503-NO1234"
    tracking_code = "customer_rejected_order_code"
    with support_app.app_context():
        db.session.add(
            Order(
                reference=order_reference,
                tracking_token=tracking_code,
                fulfilment_method="Collection",
            )
        )
        db.session.commit()

    conversation_id = _start_chat(
        customer,
        body="I already placed an order.",
    ).json["conversation"]["id"]
    customer.post(
        f"/support/conversations/{conversation_id}/messages",
        json={"body": order_reference, "client_message_id": str(uuid4())},
    )
    customer.post(
        f"/support/conversations/{conversation_id}/messages",
        json={"body": tracking_code, "client_message_id": str(uuid4())},
    )
    no_id = str(uuid4())
    mismatch = customer.post(
        f"/support/conversations/{conversation_id}/messages",
        json={"body": "I don't think", "client_message_id": no_id},
    )
    assert mismatch.status_code == 201
    assert mismatch.json["connect_to_agent"] is True
    assert "please wait" in mismatch.json["bot_message"]["body"].lower()

    retry = customer.post(
        f"/support/conversations/{conversation_id}/messages",
        json={"body": "I don't think", "client_message_id": no_id},
    )
    assert retry.status_code == 200
    assert retry.json["connect_to_agent"] is True

    escalated = customer.post(
        f"/support/conversations/{conversation_id}/escalate",
        json={"prior_customer_message_id": no_id},
    )
    assert escalated.status_code == 200
    assert escalated.json["conversation"]["escalation_requested"] is True
    assert escalated.json["customer_message"]["body"] == "I don't think"
    assert escalated.json["customer_message"]["client_message_id"] == no_id
    with support_app.app_context():
        assert SupportMessage.query.filter_by(
            conversation_id=SupportConversation.query.filter_by(
                public_id=conversation_id
            ).one().id,
            sender_type="customer",
            body="Please connect me with customer care.",
        ).count() == 0


def test_waiting_reassurance_is_delayed_idempotent_and_resets_after_customer_message(support_app):
    from app.models import SupportConversation, SupportMessage

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(customer, body="I need help with an order.")
    conversation_id = started.json["conversation"]["id"]
    assert customer.post(
        f"/support/conversations/{conversation_id}/escalate"
    ).status_code == 201

    before_due = customer.post(
        f"/support/conversations/{conversation_id}/reassurance"
    )
    assert before_due.status_code == 200
    assert before_due.json["active"] is True
    assert before_due.json["message"] is None

    with support_app.app_context():
        conversation = SupportConversation.query.filter_by(
            public_id=conversation_id
        ).one()
        conversation_pk = conversation.id
        conversation.escalation_requested_at = datetime.utcnow() - timedelta(minutes=3)
        latest_customer_message = SupportMessage.query.filter_by(
            conversation_id=conversation.id,
            sender_type="customer",
        ).order_by(SupportMessage.id.desc()).first()
        latest_customer_message.created_at = conversation.escalation_requested_at
        db.session.commit()

    first = customer.post(
        f"/support/conversations/{conversation_id}/reassurance"
    )
    repeated = customer.post(
        f"/support/conversations/{conversation_id}/reassurance"
    )
    assert first.status_code == repeated.status_code == 200
    assert first.json["message"]["id"] == repeated.json["message"]["id"]
    assert first.json["message"]["body"].startswith("We're still here!")
    assert "Amina," in first.json["message"]["body"]
    with support_app.app_context():
        assert SupportMessage.query.filter_by(
            conversation_id=conversation_pk,
            client_message_id=first.json["message"]["client_message_id"],
        ).count() == 1

    customer_message = customer.post(
        f"/support/conversations/{conversation_id}/messages",
        json={
            "body": "Just checking in.",
            "client_message_id": str(uuid4()),
        },
    )
    assert customer_message.status_code == 201
    reset = customer.post(
        f"/support/conversations/{conversation_id}/reassurance"
    )
    assert reset.status_code == 200
    assert reset.json["active"] is True
    assert reset.json["message"] is None


def test_waiting_reassurance_continues_after_claim_and_stops_after_agent_reply(support_app):
    from app.models import SupportConversation, SupportMessage

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(customer, body="I need help with an order.")
    conversation_id = started.json["conversation"]["id"]
    assert customer.post(
        f"/support/conversations/{conversation_id}/escalate"
    ).status_code == 201
    with support_app.app_context():
        conversation = SupportConversation.query.filter_by(
            public_id=conversation_id
        ).one()
        conversation.escalation_requested_at = datetime.utcnow() - timedelta(minutes=3)
        latest_customer_message = SupportMessage.query.filter_by(
            conversation_id=conversation.id,
            sender_type="customer",
        ).order_by(SupportMessage.id.desc()).first()
        latest_customer_message.created_at = conversation.escalation_requested_at
        db.session.commit()

    admin = support_app.test_client()
    _sign_in(admin, "1")
    assert admin.post(
        f"/admin/support/api/conversations/{conversation_id}/claim"
    ).status_code == 200
    while_claimed = customer.post(
        f"/support/conversations/{conversation_id}/reassurance"
    )
    assert while_claimed.status_code == 200
    assert while_claimed.json["active"] is True
    assert while_claimed.json["message"] is not None

    reply = admin.post(
        f"/admin/support/api/conversations/{conversation_id}/messages",
        json={
            "body": "A member of our team is here to help.",
            "client_message_id": str(uuid4()),
        },
    )
    assert reply.status_code == 201
    after_reply = customer.post(
        f"/support/conversations/{conversation_id}/reassurance"
    )
    assert after_reply.status_code == 200
    assert after_reply.json["active"] is False
    assert after_reply.json["agent_responded"] is True
    assert after_reply.json["message"] is None


def test_customer_can_finish_self_service_without_agent(support_app):
    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    started = _start_chat(client, topic="payments", body="I already paid.")
    conversation_id = started.json["conversation"]["id"]
    assert started.json["message"]["conversation_id"] == conversation_id
    assert any(reply["action"] == "resolve" for reply in started.json["quick_replies"])

    resolved = client.post(f"/support/conversations/{conversation_id}/resolve")

    assert resolved.status_code == 201
    assert resolved.json["conversation"]["status"] == "closed"
    assert resolved.json["conversation"]["escalation_requested"] is False
    assert "Glad I could help" in resolved.json["bot_message"]["body"]
    admin = support_app.test_client()
    _sign_in(admin, "1")
    conversations = admin.get("/admin/support/api/conversations").json["conversations"]
    assert len(conversations) == 1
    assert conversations[0]["id"] == conversation_id
    assert conversations[0]["status"] == "closed"


def test_admin_inbox_keeps_previous_conversations_after_customer_starts_a_new_chat(support_app):
    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    previous = _start_chat(customer, body="I need help with an order.")
    previous_id = previous.json["conversation"]["id"]
    assert customer.post(
        f"/support/conversations/{previous_id}/resolve"
    ).status_code == 201

    current = _start_chat(customer, body="I have another question.")
    current_id = current.json["conversation"]["id"]
    admin = support_app.test_client()
    _sign_in(admin, "1")

    response = admin.get("/admin/support/api/conversations")
    conversations = {item["id"]: item for item in response.json["conversations"]}

    assert response.status_code == 200
    assert conversations[previous_id]["status"] == "closed"
    assert conversations[current_id]["status"] == "waiting"


def test_customer_can_leave_agent_chat_and_start_a_fresh_conversation(support_app):
    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(customer, body="I need help with an order.")
    first_id = started.json["conversation"]["id"]
    other_customer = support_app.test_client()
    _sign_in_customer(other_customer, support_app, email="other-customer@example.test")
    assert other_customer.post(
        f"/support/conversations/{first_id}/leave"
    ).status_code == 404

    assert customer.post(f"/support/conversations/{first_id}/escalate").status_code == 201

    admin = support_app.test_client()
    _sign_in(admin, "1")
    assert admin.post(f"/admin/support/api/conversations/{first_id}/claim").status_code == 200

    left = customer.post(f"/support/conversations/{first_id}/leave")

    assert left.status_code == 200
    assert left.json["conversation"]["status"] == "closed"
    assert customer.get(f"/support/conversations/{first_id}/messages").status_code == 200

    next_chat = _start_chat(customer, body="I have another question.")

    assert next_chat.status_code == 201
    assert next_chat.json["conversation"]["id"] != first_id


def test_customer_attachments_are_private_and_available_to_claimed_agent(support_app):
    from app.models import SupportAttachment

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(customer, topic="payments", body="I need help with payment proof.")
    conversation_id = started.json["conversation"]["id"]
    attachment_response = customer.post(
        f"/support/conversations/{conversation_id}/messages",
        data={
            "body": "Please review this receipt.",
            "client_message_id": str(uuid4()),
            "attachment": (BytesIO(b"%PDF-1.7\nreceipt"), "receipt.pdf"),
        },
        content_type="multipart/form-data",
    )

    assert attachment_response.status_code == 201
    attachment = attachment_response.json["message"]["attachment"]
    assert attachment["filename"] == "receipt.pdf"
    assert attachment["content_type"] == "application/pdf"
    assert attachment["preview_url"]
    assert attachment_response.json["bot_message"]["body"].startswith("I’ve received your file.")
    with support_app.app_context():
        stored = db.session.get(SupportAttachment, attachment["id"])
        assert stored.data == b"%PDF-1.7\nreceipt"

    stranger = support_app.test_client()
    assert stranger.get(attachment["url"]).status_code == 404
    assert stranger.get(attachment["preview_url"]).status_code == 404
    downloaded = customer.get(attachment["url"])
    assert downloaded.status_code == 200
    assert downloaded.data == b"%PDF-1.7\nreceipt"
    assert downloaded.headers["Content-Disposition"].startswith("attachment;")
    document_preview = customer.get(attachment["preview_url"])
    assert document_preview.status_code == 200
    assert document_preview.mimetype == "application/pdf"
    assert not document_preview.headers["Content-Disposition"].startswith("attachment;")
    assert document_preview.headers["X-Content-Type-Options"] == "nosniff"

    admin = support_app.test_client()
    _sign_in(admin, "1")
    assert admin.get(attachment["url"]).status_code == 200
    assert admin.post(f"/admin/support/api/conversations/{conversation_id}/claim").status_code == 409
    assert customer.post(f"/support/conversations/{conversation_id}/escalate").status_code == 201
    assert admin.post(f"/admin/support/api/conversations/{conversation_id}/claim").status_code == 200
    agent_attachment = admin.post(
        f"/admin/support/api/conversations/{conversation_id}/messages",
        data={
            "body": "Thanks, I can see the receipt.",
            "client_message_id": str(uuid4()),
            "attachment": (BytesIO(_image_bytes()), "annotated.png"),
        },
        content_type="multipart/form-data",
    )
    assert agent_attachment.status_code == 201
    assert agent_attachment.json["message"]["attachment"]["filename"] == "annotated.png"
    assert customer.get(agent_attachment.json["message"]["attachment"]["url"]).status_code == 200


def test_customer_and_agent_images_have_private_inline_previews_and_history(support_app):
    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(customer, body="Here is a photo.")
    conversation_id = started.json["conversation"]["id"]
    customer_upload = customer.post(
        f"/support/conversations/{conversation_id}/messages",
        data={
            "body": "Here is the image.",
            "client_message_id": str(uuid4()),
            "attachment": (BytesIO(_image_bytes(size=(2000, 1000))), "customer-image.png"),
        },
        content_type="multipart/form-data",
    )

    assert customer_upload.status_code == 201
    customer_attachment = customer_upload.json["message"]["attachment"]
    assert customer_attachment["content_type"] == "image/png"
    assert customer_attachment["preview_url"]
    preview = customer.get(customer_attachment["preview_url"])
    assert preview.status_code == 200
    assert preview.mimetype == "image/webp"
    assert preview.headers["X-Content-Type-Options"] == "nosniff"
    assert not preview.headers["Content-Disposition"].startswith("attachment;")
    from PIL import Image

    with Image.open(BytesIO(preview.data)) as optimized_preview:
        assert optimized_preview.size == (960, 480)

    stranger = support_app.test_client()
    assert stranger.get(customer_attachment["preview_url"]).status_code == 404
    customer_history = customer.get(
        f"/support/conversations/{conversation_id}/messages"
    )
    persisted_customer_message = next(
        item for item in customer_history.json["messages"]
        if item["attachment"]
    )
    assert persisted_customer_message["attachment"]["preview_url"] == customer_attachment["preview_url"]

    admin = support_app.test_client()
    _sign_in(admin, "1")
    assert customer.post(f"/support/conversations/{conversation_id}/escalate").status_code == 201
    assert admin.post(
        f"/admin/support/api/conversations/{conversation_id}/claim"
    ).status_code == 200
    admin_upload = admin.post(
        f"/admin/support/api/conversations/{conversation_id}/messages",
        data={
            "body": "Thanks for sharing.",
            "client_message_id": str(uuid4()),
            "attachment": (BytesIO(_image_bytes("JPEG")), "agent-image.jpg"),
        },
        content_type="multipart/form-data",
    )

    assert admin_upload.status_code == 201
    agent_attachment = admin_upload.json["message"]["attachment"]
    assert agent_attachment["preview_url"]
    assert admin.get(agent_attachment["preview_url"]).status_code == 200
    assert customer.get(agent_attachment["preview_url"]).status_code == 200

    admin_history = admin.get(
        f"/admin/support/api/conversations/{conversation_id}/messages"
    )
    persisted_agent_message = next(
        item for item in admin_history.json["messages"]
        if item["attachment"] and item["attachment"]["filename"] == "agent-image.jpg"
    )
    assert persisted_agent_message["attachment"]["preview_url"] == agent_attachment["preview_url"]


def test_support_attachment_rejects_mismatched_and_unsupported_files(support_app):
    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(customer)
    conversation_id = started.json["conversation"]["id"]

    mismatched = customer.post(
        f"/support/conversations/{conversation_id}/messages",
        data={
            "body": "",
            "client_message_id": str(uuid4()),
            "attachment": (BytesIO(b"not a pdf"), "receipt.pdf"),
        },
        content_type="multipart/form-data",
    )
    unsupported = customer.post(
        f"/support/conversations/{conversation_id}/messages",
        data={
            "body": "",
            "client_message_id": str(uuid4()),
            "attachment": (BytesIO(b"<script>alert(1)</script>"), "receipt.svg"),
        },
        content_type="multipart/form-data",
    )

    assert mismatched.status_code == 400
    assert "contents do not match" in mismatched.json["error"]
    assert unsupported.status_code == 400
    assert "PDF, PNG" in unsupported.json["error"]

    malformed_image = customer.post(
        f"/support/conversations/{conversation_id}/messages",
        data={
            "body": "",
            "client_message_id": str(uuid4()),
            "attachment": (BytesIO(b"\x89PNG\r\n\x1a\nnot-an-image"), "broken.png"),
        },
        content_type="multipart/form-data",
    )
    assert malformed_image.status_code == 400
    assert "image is invalid" in malformed_image.json["error"]

    oversized = customer.post(
        f"/support/conversations/{conversation_id}/messages",
        data={
            "body": "",
            "client_message_id": str(uuid4()),
            "attachment": (
                BytesIO(b"x" * (3 * 1024 * 1024 + 1)),
                "oversized.txt",
            ),
        },
        content_type="multipart/form-data",
    )
    assert oversized.status_code == 400
    assert "3 MB or smaller" in oversized.json["error"]

    oversized_dimensions = customer.post(
        f"/support/conversations/{conversation_id}/messages",
        data={
            "body": "",
            "client_message_id": str(uuid4()),
            "attachment": (BytesIO(_image_bytes(size=(5000, 5000))), "huge.png"),
        },
        content_type="multipart/form-data",
    )
    assert oversized_dimensions.status_code == 400
    assert "20 megapixels" in oversized_dimensions.json["error"]


def test_customer_can_download_only_their_chat_transcript(support_app):
    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(customer, body="Can you help me?")
    conversation_id = started.json["conversation"]["id"]

    transcript = customer.get(f"/support/conversations/{conversation_id}/transcript")
    stranger = support_app.test_client().get(
        f"/support/conversations/{conversation_id}/transcript"
    )

    assert transcript.status_code == 200
    assert "attachment" in transcript.headers["Content-Disposition"]
    assert b"Can you help me?" in transcript.data
    assert b"FityStores Assistant" in transcript.data
    assert stranger.status_code == 404


def test_support_inbox_requires_admin_and_shows_customer_contact_only_to_admin(support_app):
    unauthenticated = support_app.test_client()
    assert unauthenticated.get("/admin/support/").status_code in {302, 401}

    customer = support_app.test_client()
    _sign_in_customer(
        customer,
        support_app,
        email="private@example.test",
        display_name="Private Customer",
    )
    private_chat = _start_chat(
        customer,
        topic="orders",
        first_name="Chat",
        last_name="Name",
        body="I need help with an order.",
    )
    assert private_chat.status_code == 201
    conversation_id = private_chat.json["conversation"]["id"]

    admin = support_app.test_client()
    _sign_in(admin, "1")
    with support_app.app_context():
        admin_user = AdminUser.query.filter_by(username="support-owner").first()
        assert admin_user.id == 1

    response = admin.get("/admin/support/api/conversations")
    assert response.status_code == 200
    assert len(response.json["conversations"]) == 1

    escalation = customer.post(f"/support/conversations/{conversation_id}/escalate")
    assert escalation.status_code == 201
    response = admin.get("/admin/support/api/conversations")
    conversations = {item["id"]: item for item in response.json["conversations"]}
    account_chat = conversations[conversation_id]
    assert account_chat["customer_email"] == "private@example.test"
    assert account_chat["customer_name"] == "Chat Name"
    dashboard = admin.get("/admin/support/")
    assert dashboard.status_code == 200
    assert b"data-support-admin" in dashboard.data
    assert b"data-support-profile-open" in dashboard.data
    assert b"data-support-profile-dialog" in dashboard.data
    assert b"Loading conversations" in dashboard.data
    assert b"data-support-admin-search" in dashboard.data
    assert b"data-support-admin-filter=\"needs-agent\"" in dashboard.data
    assert b"data-support-admin-details-toggle" in dashboard.data
    assert b"data-support-admin-emoji-toggle" in dashboard.data
    assert b"support-admin.js" in dashboard.data
    assert b"data-support-widget" not in dashboard.data
    transcript = admin.get(
        f"/admin/support/api/conversations/{conversation_id}/transcript"
    )
    assert transcript.status_code == 200
    assert b"I need help with an order." in transcript.data
    assert customer.get("/admin/support/api/conversations").status_code == 403


def test_admin_conversation_list_query_count_stays_bounded(support_app):
    from sqlalchemy import event

    from app.models import SupportConversation, SupportMessage

    with support_app.app_context():
        accounts = [
            CustomerAccount(
                email=f"support-list-{index}@example.test",
                display_name=f"Customer {index}",
                email_verified_at=datetime.utcnow(),
            )
            for index in range(5)
        ]
        db.session.add_all(accounts)
        db.session.flush()
        for index, account in enumerate(accounts):
            conversation = SupportConversation(
                public_id=f"support-list-{index}",
                account_id=account.id,
                customer_first_name="Customer",
                customer_last_name=str(index),
                topic="orders",
                status="waiting",
            )
            db.session.add(conversation)
            db.session.flush()
            db.session.add(
                SupportMessage(
                    conversation_id=conversation.id,
                    sender_type="customer",
                    sender_account_id=account.id,
                    sender_name=f"Customer {index}",
                    client_message_id=str(uuid4()),
                    body="Please check my order.",
                )
            )
        db.session.commit()
        engine = db.engine

    statements = []

    def record_query(_connection, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record_query)
    try:
        admin = support_app.test_client()
        _sign_in(admin, "1")
        response = admin.get("/admin/support/api/conversations")
    finally:
        event.remove(engine, "before_cursor_execute", record_query)

    assert response.status_code == 200
    assert len(response.json["conversations"]) == 5
    assert len(statements) <= 12


def test_admin_email_deep_link_can_load_closed_conversation(support_app):
    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    created = _start_chat(
        customer,
        topic="orders",
        first_name="Amina",
        last_name="Wanjiku",
        body="I need help with my order.",
    )
    assert created.status_code == 201
    conversation_id = created.json["conversation"]["id"]
    assert customer.post(
        f"/support/conversations/{conversation_id}/resolve"
    ).status_code == 201

    admin = support_app.test_client()
    _sign_in(admin, "1")
    response = admin.get(f"/admin/support/api/conversations/{conversation_id}")
    inbox = admin.get("/admin/support/api/conversations")

    assert response.status_code == 200
    assert any(item["id"] == conversation_id for item in inbox.json["conversations"])
    conversation = response.json["conversation"]
    assert conversation["id"] == conversation_id
    assert conversation["status"] == "closed"
    assert conversation["customer_name"] == "Amina Wanjiku"
    assert conversation["last_message"]["sender_name"] == "FityStores Assistant"
    assert customer.get(
        f"/admin/support/api/conversations/{conversation_id}"
    ).status_code == 403


def test_support_email_link_survives_admin_login(support_app):
    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    created = _start_chat(
        customer,
        topic="orders",
        first_name="Amina",
        last_name="Wanjiku",
        body="I need help with my order.",
    )
    conversation_id = created.json["conversation"]["id"]
    target = f"/admin/support/?conversation={conversation_id}"

    admin = customer
    login_redirect = admin.get(target)
    assert login_redirect.status_code == 302
    login_url = login_redirect.headers["Location"]
    login_page = admin.get(login_url)
    assert login_page.status_code == 200
    assert (
        f'name="next" value="{target}"'.encode()
        in login_page.data
    )

    signed_in = admin.post(
        login_url,
        data={
            "username": "support-owner",
            "password": "test-password",
            "next": target,
        },
    )
    assert signed_in.status_code == 302
    assert signed_in.headers["Location"] == target
    dashboard = admin.get(target)
    assert dashboard.status_code == 200
    assert b"data-support-admin" in dashboard.data
    detail = admin.get(
        f"/admin/support/api/conversations/{conversation_id}"
    )
    assert detail.status_code == 200
    assert detail.json["conversation"]["customer_name"] == "Amina Wanjiku"
    messages = admin.get(
        f"/admin/support/api/conversations/{conversation_id}/messages?after=0"
    )
    assert messages.status_code == 200
    assert any(
        item["sender_type"] == "customer"
        and item["body"] == "I need help with my order."
        for item in messages.json["messages"]
    )

    unsafe_login = support_app.test_client().post(
        "/admin/login",
        data={
            "username": "support-owner",
            "password": "test-password",
            "next": "https://example.invalid/",
        },
    )
    assert unsafe_login.status_code == 302
    assert unsafe_login.headers["Location"] == "/admin/"


def test_support_launcher_is_present_on_storefront_only(support_client):
    storefront = support_client.get("/")
    assert storefront.status_code == 200
    assert b"data-support-widget" in storefront.data
    assert b"data-support-launcher" in storefront.data
    assert b"data-support-minimize" in storefront.data
    assert b'data-support-close aria-label="Leave and close support chat"' in storefront.data
    assert b"data-support-scroll" in storefront.data
    assert b"data-support-quick-replies" in storefront.data
    assert b"data-support-agent-avatar" in storefront.data
    assert b"data-support-emoji-picker" in storefront.data
    assert b"data-support-close-confirm" in storefront.data
    assert b'<span class="fity-support-label">Chat</span>' in storefront.data
    assert b'data-support-signin' in storefront.data
    assert b"data-support-settings-toggle" in storefront.data
    assert b"data-support-download" in storefront.data
    assert b"data-support-file" in storefront.data
    assert b"data-support-spinner" in storefront.data
    assert b'href="/account/login?next=/' in storefront.data
    assert b"Continue with email" in storefront.data
    assert b"support-chat.js" in storefront.data
    assert b"support-admin.js" not in storefront.data
    assert b"cdn.socket.io" not in storefront.data

    login = support_client.get("/account/login?next=%2F%3Fsupport_chat%3D1")
    assert login.status_code == 200
    assert b'name="next" value="/?support_chat=1"' in login.data

    admin_page = support_client.get("/admin/support/")
    assert admin_page.status_code in {302, 401}


def test_support_agent_invitation_username_login_and_activation(support_app, monkeypatch):
    from app.models import EmailMessage, SupportAgentInvitation

    manager = support_app.test_client()
    _sign_in(manager, "1")
    with support_app.app_context():
        owner = db.session.get(AdminUser, 1)
        owner.role = "owner"
        owner.email = "owner@example.com"
        db.session.commit()

    invited = manager.post(
        "/admin/support/api/agents/invitations",
        json={
            "name": "Amina Wanjiku",
            "username": "Amina.Wanjiku",
            "email": "amina@example.com",
        },
    )
    assert invited.status_code == 201, invited.json
    assert invited.json["agent"]["username"] == "amina.wanjiku"
    duplicate_username = manager.post(
        "/admin/support/api/agents/invitations",
        json={
            "name": "Another Agent",
            "username": "AMINA.WANJIKU",
            "email": "another-agent@example.com",
        },
    )
    assert duplicate_username.status_code == 409
    assert manager.get("/admin/support/team").status_code == 200
    owner_dashboard = manager.get("/admin/support/")
    assert b"site-header" in owner_dashboard.data
    assert b"Admin dashboard" in owner_dashboard.data

    with support_app.app_context():
        agent = AdminUser.query.filter_by(email="amina@example.com").one()
        invitation = SupportAgentInvitation.query.filter_by(admin_user_id=agent.id).one()
        email = EmailMessage.query.filter_by(
            idempotency_key=f"support_agent_invitation:{invitation.id}"
        ).one()
        token = re.search(
            r"/agent-invitations/([A-Za-z0-9_-]+)",
            email.text_body,
        ).group(1)
        agent_id = agent.id
        assert "Your login username is: amina.wanjiku" in email.text_body
        assert "sign in at /support" in email.text_body
        assert "focused Support Inbox dashboard" in email.text_body
        assert "cannot access store management or unrelated admin pages" in email.text_body
        assert "Chats assigned to another agent are read-only" in email.text_body
        assert "request a display-name change for manager approval" in email.text_body

    agent_client = support_app.test_client()
    invitation_page = agent_client.get(f"/support/agent-invitations/{token}")
    assert invitation_page.status_code == 200
    assert b"amina.wanjiku" in invitation_page.data
    assert b'minlength="12"' in invitation_page.data
    too_short = agent_client.post(
        f"/support/agent-invitations/{token}",
        data={"password": "short", "password_confirmation": "short"},
    )
    assert too_short.status_code == 200
    assert b"at least 12 characters" in too_short.data
    activated = agent_client.post(
        f"/support/agent-invitations/{token}",
        data={
            "password": "a-secure-agent-password",
            "password_confirmation": "a-secure-agent-password",
        },
    )
    assert activated.status_code == 302
    assert activated.headers["Location"] == "/support/login"
    dashboard_redirect = agent_client.get("/admin/support/")
    assert dashboard_redirect.status_code == 302
    assert dashboard_redirect.headers["Location"].startswith("/support/login?next=")
    assert agent_client.get("/support").headers["Location"] == "/support/login"
    login_page = agent_client.get("/support/login")
    assert login_page.status_code == 200
    assert b"Support workspace sign in" in login_page.data
    assert b"site-header" not in login_page.data
    unsafe_next = agent_client.get("/support/login?next=https%3A%2F%2Fexample.com")
    assert b'name="next" value="/admin/support/"' in unsafe_next.data
    invalid_login = agent_client.post(
        "/support/login",
        data={"username": "amina.wanjiku", "password": "wrong-password"},
    )
    assert invalid_login.status_code == 200
    assert b"Invalid username or password." in invalid_login.data
    signed_in = agent_client.post(
        "/support/login",
        data={"username": "AMINA.WANJIKU", "password": "a-secure-agent-password"},
    )
    assert signed_in.status_code == 302
    assert signed_in.headers["Location"] == "/admin/support/"
    profile_response = agent_client.get("/admin/support/api/agent/profile")
    assert profile_response.status_code == 200
    assert profile_response.headers["Cache-Control"] == "private, no-store"
    dashboard = agent_client.get("/admin/support/")
    assert dashboard.status_code == 200
    assert b"site-header" not in dashboard.data
    assert b"enhanced-footer" not in dashboard.data
    assert b"Admin dashboard" not in dashboard.data
    assert b"Sign out" in dashboard.data
    assert b"data-support-profile-image-upload" in dashboard.data
    assert b"data-support-name-request-value" in dashboard.data
    assert agent_client.get("/admin/").status_code == 403
    assert agent_client.get("/admin/design-studio").status_code == 403
    assert agent_client.get("/admin/support/team").status_code == 403
    assert agent_client.delete(
        f"/admin/support/api/agents/{agent_id}"
    ).status_code == 403
    assert agent_client.get(f"/support/agent-invitations/{token}").status_code == 410
    from PIL import Image
    import app.support.agent_management as agent_management

    monkeypatch.setattr(
        agent_management,
        "upload_image_bytes",
        lambda *_args, **_kwargs: {"secure_url": "https://images.example.test/agent.png"},
    )
    image = BytesIO()
    Image.new("RGB", (1, 1), color="red").save(image, format="PNG")
    image.seek(0)
    uploaded_image = agent_client.post(
        "/admin/support/api/agent/profile-image",
        data={"image": (image, "agent.png")},
        content_type="multipart/form-data",
    )
    assert uploaded_image.status_code == 200
    assert uploaded_image.json["profile_image_url"] == "https://images.example.test/agent.png"
    updated_dashboard = agent_client.get("/admin/support/")
    assert b"https://images.example.test/agent.png" in updated_dashboard.data
    profile = agent_client.patch(
        "/admin/support/api/agent/profile",
        json={"biography": "Helps with payment and delivery questions.", "display_name": "Changed"},
    )
    assert profile.status_code == 200
    assert profile.json["display_name"] == "Amina Wanjiku"
    requested_name = agent_client.post(
        "/admin/support/api/agent/name-change-requests",
        json={"requested_name": "Amina Support"},
    )
    assert requested_name.status_code == 201
    changes = manager.get("/admin/support/api/agents").json["name_change_requests"]
    reviewed = manager.post(
        f"/admin/support/api/agents/{agent_id}/name-change-requests/{changes[0]['id']}",
        json={"decision": "approved"},
    )
    assert reviewed.status_code == 200
    assert reviewed.json["display_name"] == "Amina Support"
    password_change = agent_client.post(
        "/admin/support/api/agent/password",
        json={
            "current_password": "a-secure-agent-password",
            "new_password": "another-secure-agent-password",
            "password_confirmation": "another-secure-agent-password",
        },
    )
    assert password_change.status_code == 200

    email_login = support_app.test_client()
    admin_portal_login = email_login.post(
        "/admin/login",
        data={"username": "AMINA.WANJIKU", "password": "another-secure-agent-password"},
    )
    assert admin_portal_login.status_code == 302
    assert admin_portal_login.headers["Location"] == "/support/login"
    assert email_login.get("/admin/support/").status_code == 302
    support_portal_login = email_login.post(
        "/support/login",
        data={"username": "AMINA.WANJIKU", "password": "another-secure-agent-password"},
    )
    assert support_portal_login.status_code == 302
    assert support_portal_login.headers["Location"] == "/admin/support/"
    with support_app.app_context():
        activated_agent = db.session.get(AdminUser, agent_id)
        assert activated_agent.active is True
        assert activated_agent.email_verified_at is not None


def test_knowledge_trainer_invitation_and_restricted_workspace(support_app):
    from app.models import EmailMessage, SupportAgentInvitation, SupportBotFAQ

    manager = support_app.test_client()
    _sign_in(manager, "1")
    with support_app.app_context():
        owner = db.session.get(AdminUser, 1)
        owner.role = "owner"
        owner.email = "owner@example.com"
        db.session.commit()

    invitation_response = manager.post(
        "/admin/support/knowledge/trainers/invitations",
        data={
            "name": "Bot Trainer",
            "username": "bot.trainer",
            "email": "trainer@example.com",
        },
    )
    assert invitation_response.status_code == 302
    assert invitation_response.headers["Location"] == "/admin/support/knowledge"

    with support_app.app_context():
        trainer = AdminUser.query.filter_by(username="bot.trainer").one()
        invitation = SupportAgentInvitation.query.filter_by(
            admin_user_id=trainer.id
        ).one()
        email = EmailMessage.query.filter_by(
            idempotency_key=f"support_agent_invitation:{invitation.id}"
        ).one()
        token = re.search(
            r"/agent-invitations/([A-Za-z0-9_-]+)",
            email.text_body,
        ).group(1)
        trainer_id = trainer.id
        active_faq = SupportBotFAQ(
            title="Existing delivery FAQ",
            topic="delivery",
            question="How long does delivery take?",
            answer="Delivery timing depends on your location.",
            status="active",
            active=True,
        )
        db.session.add(active_faq)
        db.session.commit()
        active_faq_id = active_faq.id
        assert trainer.support_knowledge_only is True
        assert "knowledge workspace" in email.text_body
        assert "cannot access customer conversations" in email.text_body

    team_response = manager.get("/admin/support/api/agents")
    assert team_response.status_code == 200
    assert team_response.json["agents"] == []
    assert team_response.json["invitations"] == []
    knowledge_page = manager.get("/admin/support/knowledge")
    assert knowledge_page.status_code == 200
    assert b"Training access" in knowledge_page.data
    assert b"bot.trainer" in knowledge_page.data

    trainer_client = support_app.test_client()
    activation_page = trainer_client.get(f"/support/agent-invitations/{token}")
    assert activation_page.status_code == 200
    assert b"knowledge-only trainer account" in activation_page.data
    assert b'minlength="12"' not in activation_page.data
    empty_password = trainer_client.post(
        f"/support/agent-invitations/{token}",
        data={"password": "", "password_confirmation": ""},
    )
    assert empty_password.status_code == 200
    assert b"Choose a password." in empty_password.data
    activated = trainer_client.post(
        f"/support/agent-invitations/{token}",
        data={
            "password": "fit",
            "password_confirmation": "fit",
        },
    )
    assert activated.status_code == 302
    login = trainer_client.post(
        "/support/login",
        data={
            "username": "bot.trainer",
            "password": "fit",
        },
    )
    assert login.status_code == 302
    assert login.headers["Location"] == "/admin/support/knowledge"

    workspace = trainer_client.get("/admin/support/knowledge")
    assert workspace.status_code == 200
    assert b"Action when this entry matches" in workspace.data
    assert workspace.headers["Cache-Control"] == "private, no-store"
    assert b"Knowledge-only trainer access" in workspace.data
    assert b"Conversation review" not in workspace.data
    assert b"Retrieval settings" not in workspace.data
    assert b"Back to inbox" not in workspace.data
    assert b"Only administrators can change or publish approved knowledge." in workspace.data
    assert trainer_client.get("/admin/support/").headers["Location"] == (
        "/admin/support/knowledge"
    )
    assert trainer_client.get("/admin/support/team").status_code == 403
    assert trainer_client.get("/admin/support/api/agents/available").status_code == 403
    assert trainer_client.get("/admin/").status_code == 403
    assert trainer_client.post(
        "/admin/support/knowledge/settings",
        data={
            "confidence_threshold": "0.5",
            "max_results": "5",
            "generation_enabled": "1",
        },
    ).status_code == 403
    assert trainer_client.post(
        f"/admin/support/knowledge/faq/{active_faq_id}",
        data={
            "title": "Changed by trainer",
            "topic": "delivery",
            "question": "How long does delivery take?",
            "answer": "A replacement response.",
            "language": "en",
            "priority": "0",
            "status": "active",
        },
    ).status_code == 403
    assert trainer_client.post(
        "/admin/support/knowledge/relationships",
        data={
            "source_faq_id": active_faq_id,
            "target_faq_id": active_faq_id + 1,
            "relationship_type": "related",
        },
    ).status_code == 403

    create_faq = trainer_client.post(
        "/admin/support/knowledge/faq",
        data={
            "title": "Delivery timing",
            "topic": "delivery",
            "question": "When will my order arrive?",
            "variations": "",
            "keywords": "delivery, shipping",
            "answer": "You can check the delivery estimate from your order details.",
            "language": "en",
            "priority": "0",
            "status": "active",
            "review_date": "",
            "action_type": "show_products",
        },
    )
    assert create_faq.status_code == 302
    with support_app.app_context():
        faq = SupportBotFAQ.query.filter_by(title="Delivery timing").one()
        assert faq.updated_by_admin_id == trainer_id
        assert faq.status == "draft"
        assert faq.action_type == "show_products"

    disabled = manager.post(
        f"/admin/support/knowledge/trainers/{trainer_id}/active",
        data={"active": "false"},
    )
    assert disabled.status_code == 302
    with support_app.app_context():
        assert db.session.get(AdminUser, trainer_id).active is False
    blocked_after_disable = trainer_client.get("/admin/support/knowledge")
    assert blocked_after_disable.status_code == 302
    assert blocked_after_disable.headers["Location"].startswith("/admin/login")


def test_removing_support_agent_releases_email_and_username(support_app):
    from app.models import (
        EmailMessage,
        SupportAgentInvitation,
        SupportAuditEvent,
        SupportConversation,
    )

    manager = support_app.test_client()
    _sign_in(manager, "1")
    with support_app.app_context():
        owner = db.session.get(AdminUser, 1)
        owner.role = "owner"
        owner.email = "owner@example.com"
        db.session.commit()

    invite_payload = {
        "name": "Amina Wanjiku",
        "username": "amina.wanjiku",
        "email": "amina@example.com",
    }
    original_invitation = manager.post(
        "/admin/support/api/agents/invitations",
        json=invite_payload,
    )
    assert original_invitation.status_code == 201
    agent_id = original_invitation.json["agent"]["id"]

    duplicate_email = manager.post(
        "/admin/support/api/agents/invitations",
        json={**invite_payload, "username": "amina.revised"},
    )
    assert duplicate_email.status_code == 409
    assert "Remove that agent" in duplicate_email.json["error"]

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    conversation_id = _start_chat(customer).json["conversation"]["id"]
    with support_app.app_context():
        conversation = SupportConversation.query.filter_by(
            public_id=conversation_id
        ).one()
        conversation.assigned_admin_id = agent_id
        conversation.status = "assigned"
        invitation = SupportAgentInvitation.query.filter_by(
            admin_user_id=agent_id
        ).one()
        invitation_email = EmailMessage.query.filter_by(
            idempotency_key=f"support_agent_invitation:{invitation.id}"
        ).one()
        token = re.search(
            r"/agent-invitations/([A-Za-z0-9_-]+)",
            invitation_email.text_body,
        ).group(1)
        db.session.commit()

    removed = manager.delete(f"/admin/support/api/agents/{agent_id}")
    assert removed.status_code == 200
    assert removed.json["removed"] is True
    assert manager.get(f"/support/agent-invitations/{token}").status_code == 410

    reinvited = manager.post(
        "/admin/support/api/agents/invitations",
        json=invite_payload,
    )
    assert reinvited.status_code == 201, reinvited.json
    assert reinvited.json["agent"]["username"] == "amina.wanjiku"
    listed_agents = manager.get("/admin/support/api/agents").json["agents"]
    assert [agent["id"] for agent in listed_agents] == [reinvited.json["agent"]["id"]]

    with support_app.app_context():
        removed_agent = db.session.get(AdminUser, agent_id)
        conversation = SupportConversation.query.filter_by(
            public_id=conversation_id
        ).one()
        old_invitation = SupportAgentInvitation.query.filter_by(
            admin_user_id=agent_id
        ).one()
        assert removed_agent.deleted_at is not None
        assert removed_agent.email is None
        assert removed_agent.username.startswith("removed-agent-")
        assert removed_agent.active is False
        assert removed_agent.display_name == "Amina Wanjiku"
        assert old_invitation.revoked_at is not None
        assert conversation.assigned_admin_id is None
        assert conversation.status == "waiting"
        assert SupportAuditEvent.query.filter_by(
            event_type="agent_removed",
            target_admin_id=agent_id,
        ).count() == 1


def test_support_platform_migration_adds_trainer_access_fields(support_app):
    from sqlalchemy import inspect, text

    with support_app.app_context():
        db.session.add(
            AdminUser(
                username="owner",
                password_hash=generate_password_hash("test-password"),
                role="owner",
            )
        )
        db.session.commit()
        db.session.execute(text("ALTER TABLE admin_user DROP COLUMN deleted_at"))
        db.session.execute(text("ALTER TABLE admin_user DROP COLUMN support_knowledge_only"))
        db.session.commit()

    result = support_app.test_cli_runner().invoke(
        args=[
            "migrate-support-platform-schema",
            "--confirmation",
            "APPLY SUPPORT PLATFORM MIGRATION",
            "--backup-confirmation",
            "I HAVE A VERIFIED RESTORABLE BACKUP",
        ]
    )
    assert result.exit_code == 0, result.output
    with support_app.app_context():
        columns = {
            column["name"] for column in inspect(db.engine).get_columns("admin_user")
        }
        assert {"deleted_at", "support_knowledge_only"} <= columns


def test_private_notes_and_transfer_stay_out_of_customer_transcript(support_app):
    from app.models import SupportAgentPresence, SupportConversation

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    conversation_id = _start_chat(customer).json["conversation"]["id"]
    assert customer.post(f"/support/conversations/{conversation_id}/escalate").status_code == 201

    with support_app.app_context():
        first = AdminUser(
            username="agent-one",
            email="agent-one@example.test",
            password_hash=generate_password_hash("test-password"),
            role="support_agent",
            active=True,
            display_name="Agent One",
        )
        second = AdminUser(
            username="agent-two",
            email="agent-two@example.test",
            password_hash=generate_password_hash("test-password"),
            role="support_agent",
            active=True,
            display_name="Agent Two",
            profile_image_url="/static/uploads/agent-two.jpg",
        )
        db.session.add_all([first, second])
        db.session.flush()
        first_id, second_id = first.id, second.id
        now = datetime.utcnow()
        db.session.add_all(
            [
                SupportAgentPresence(admin_id=first_id, status="available", heartbeat_at=now),
                SupportAgentPresence(admin_id=second_id, status="available", heartbeat_at=now),
            ]
        )
        db.session.commit()

    agent = support_app.test_client()
    _sign_in(agent, str(first_id))
    claimed = agent.post(f"/admin/support/api/conversations/{conversation_id}/claim")
    assert claimed.status_code == 200
    added_note = agent.post(
        f"/admin/support/api/conversations/{conversation_id}/internal-notes",
        json={"body": "Check the payment reference before replying."},
    )
    assert added_note.status_code == 201
    assert agent.get(
        f"/admin/support/api/conversations/{conversation_id}/internal-notes"
    ).json["notes"][0]["body"] == "Check the payment reference before replying."

    transfer = agent.post(
        f"/admin/support/api/conversations/{conversation_id}/transfer",
        json={"agent_id": second_id},
    )
    assert transfer.status_code == 200
    assert transfer.json["conversation"]["assigned"] == "Agent Two"
    assert transfer.json["conversation"]["assigned_agent"] == {
        "name": "Agent Two",
        "profile_image_url": "/static/uploads/agent-two.jpg",
    }
    assert agent.get(
        f"/admin/support/api/conversations/{conversation_id}/internal-notes"
    ).status_code == 404

    customer_history = customer.get(
        f"/support/conversations/{conversation_id}/messages"
    )
    assert customer_history.json["conversation"]["assigned_agent"] == {
        "name": "Agent Two",
        "profile_image_url": "/static/uploads/agent-two.jpg",
    }
    customer_messages = customer_history.json["messages"]
    assert all("Check the payment reference" not in item["body"] for item in customer_messages)


def test_support_agent_can_open_initial_chat_email_link_read_only(support_app):
    from app.models import SupportConversation

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    conversation_id = _start_chat(
        customer,
        topic="products",
        body="I have a product question.",
    ).json["conversation"]["id"]

    assigned_customer = support_app.test_client()
    _sign_in_customer(
        assigned_customer,
        support_app,
        email="assigned-customer@example.test",
    )
    assigned_conversation_id = _start_chat(assigned_customer).json["conversation"]["id"]

    with support_app.app_context():
        agent = AdminUser(
            username="read-only-agent",
            email="read-only-agent@example.com",
            password_hash=generate_password_hash("test-password"),
            role="support_agent",
            active=True,
            display_name="Read Only Agent",
        )
        assigned_agent = AdminUser(
            username="assigned-agent",
            email="assigned-agent@example.com",
            password_hash=generate_password_hash("test-password"),
            role="support_agent",
            active=True,
            display_name="Assigned Agent",
        )
        db.session.add_all([agent, assigned_agent])
        db.session.flush()
        assigned_conversation = SupportConversation.query.filter_by(
            public_id=assigned_conversation_id
        ).one()
        assigned_conversation.assigned_admin_id = assigned_agent.id
        assigned_conversation.status = "assigned"
        assigned_conversation.escalation_requested_at = datetime.utcnow()
        db.session.commit()
        agent_id = agent.id

    agent_client = support_app.test_client()
    _sign_in(agent_client, str(agent_id))
    assert agent_client.get(
        f"/admin/support/?conversation={conversation_id}"
    ).status_code == 200
    inbox = agent_client.get("/admin/support/api/conversations")
    assert inbox.status_code == 200
    inbox_items = {item["id"]: item for item in inbox.json["conversations"]}
    inbox_ids = set(inbox_items)
    assert conversation_id in inbox_ids
    assert assigned_conversation_id in inbox_ids
    assert inbox_items[conversation_id]["customer_email"] == "customer@example.test"
    assert (
        inbox_items[assigned_conversation_id]["customer_email"]
        == "assigned-customer@example.test"
    )
    assert agent_client.get(
        f"/admin/support/api/conversations/{conversation_id}"
    ).status_code == 200
    assert agent_client.get(
        f"/admin/support/api/conversations/{conversation_id}/messages?after=0"
    ).status_code == 200
    assert agent_client.post(
        f"/admin/support/api/conversations/{conversation_id}/claim"
    ).status_code == 409
    assert agent_client.post(
        f"/admin/support/api/conversations/{conversation_id}/messages",
        json={"body": "Reply before escalation.", "client_message_id": str(uuid4())},
    ).status_code == 409
    assert agent_client.get(
        f"/admin/support/api/conversations/{conversation_id}/internal-notes"
    ).status_code == 404
    assert agent_client.get(
        f"/admin/support/api/conversations/{assigned_conversation_id}"
    ).status_code == 200
    assert agent_client.get(
        f"/admin/support/api/conversations/{assigned_conversation_id}/messages?after=0"
    ).status_code == 200
    assert agent_client.post(
        f"/admin/support/api/conversations/{assigned_conversation_id}/messages",
        json={"body": "Reply to another agent's chat.", "client_message_id": str(uuid4())},
    ).status_code == 409
    assert agent_client.post(
        f"/admin/support/api/conversations/{assigned_conversation_id}/claim"
    ).status_code == 409
    assert agent_client.post(
        f"/admin/support/api/conversations/{assigned_conversation_id}/close"
    ).status_code == 403
    assert agent_client.post(
        f"/admin/support/api/conversations/{assigned_conversation_id}/transfer",
        json={"agent_id": 1},
    ).status_code == 403
    assert agent_client.get(
        f"/admin/support/api/conversations/{assigned_conversation_id}/internal-notes"
    ).status_code == 404


def test_owner_can_grant_and_revoke_support_management_permission(support_app):
    with support_app.app_context():
        owner = db.session.get(AdminUser, 1)
        owner.role = "owner"
        manager = AdminUser(
            username="support-manager",
            password_hash=generate_password_hash("test-password"),
            role="admin",
        )
        db.session.add(manager)
        db.session.commit()
        manager_id = manager.id

    manager_client = support_app.test_client()
    _sign_in(manager_client, str(manager_id))
    assert manager_client.get("/admin/support/team").status_code == 403

    owner_client = support_app.test_client()
    _sign_in(owner_client, "1")
    grant = owner_client.post(
        f"/admin/support/api/admins/{manager_id}/support-management",
        json={"allowed": True},
    )
    assert grant.status_code == 200
    assert manager_client.get("/admin/support/team").status_code == 200

    revoke = owner_client.post(
        f"/admin/support/api/admins/{manager_id}/support-management",
        json={"allowed": False},
    )
    assert revoke.status_code == 200
    assert manager_client.get("/admin/support/team").status_code == 403


def test_customer_can_rate_closed_agent_conversation_only_once(support_app):
    from app.models import SupportConversation

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    conversation_id = _start_chat(customer).json["conversation"]["id"]
    assert customer.post(f"/support/conversations/{conversation_id}/escalate").status_code == 201

    admin = support_app.test_client()
    _sign_in(admin, "1")
    assert admin.post(f"/admin/support/api/conversations/{conversation_id}/claim").status_code == 200
    assert admin.post(f"/admin/support/api/conversations/{conversation_id}/close").status_code == 200
    rating = customer.post(
        f"/support/conversations/{conversation_id}/rating",
        json={"rating": 5, "comment": "Quick and helpful."},
    )
    assert rating.status_code == 201
    assert rating.json["rating"] == 5
    assert customer.post(
        f"/support/conversations/{conversation_id}/rating",
        json={"rating": 4},
    ).status_code == 409

    with support_app.app_context():
        conversation = SupportConversation.query.filter_by(public_id=conversation_id).one()
        assert conversation.customer_rating == 5
        assert conversation.customer_rating_comment == "Quick and helpful."


def test_customer_can_rate_assistant_resolved_conversation(support_app):
    from app.models import SupportConversation

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    conversation_id = _start_chat(customer).json["conversation"]["id"]

    resolved = customer.post(f"/support/conversations/{conversation_id}/resolve")
    assert resolved.status_code == 201
    assert resolved.json["conversation"]["status"] == "closed"
    assert "rate your support experience" in resolved.json["bot_message"]["body"].lower()

    rating = customer.post(
        f"/support/conversations/{conversation_id}/rating",
        json={"rating": 5, "comment": "That answered my question."},
    )
    assert rating.status_code == 201
    assert rating.json["rating"] == 5

    with support_app.app_context():
        conversation = SupportConversation.query.filter_by(public_id=conversation_id).one()
        assert conversation.customer_rating == 5


def test_agent_can_end_chat_and_customer_review_updates_agent_stats(support_app):
    from app.models import SupportAgentPresence

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    conversation_id = _start_chat(customer).json["conversation"]["id"]
    assert customer.post(f"/support/conversations/{conversation_id}/escalate").status_code == 201

    with support_app.app_context():
        agent = AdminUser(
            username="rating-agent",
            email="rating-agent@example.test",
            password_hash=generate_password_hash("test-password"),
            role="support_agent",
            active=True,
            display_name="Rating Agent",
        )
        db.session.add(agent)
        db.session.flush()
        agent_id = agent.id
        db.session.add(
            SupportAgentPresence(
                admin_id=agent_id,
                status="available",
                heartbeat_at=datetime.utcnow(),
            )
        )
        db.session.commit()

    agent_client = support_app.test_client()
    _sign_in(agent_client, str(agent_id))
    assert agent_client.post(
        f"/admin/support/api/conversations/{conversation_id}/claim"
    ).status_code == 200
    ended = agent_client.post(
        f"/admin/support/api/conversations/{conversation_id}/close"
    )
    assert ended.status_code == 200
    assert ended.json["conversation"]["status"] == "closed"

    rating = customer.post(
        f"/support/conversations/{conversation_id}/rating",
        json={"rating": 5, "comment": "Quick and helpful."},
    )
    assert rating.status_code == 201

    with support_app.app_context():
        db.session.get(AdminUser, 1).role = "owner"
        db.session.commit()
    manager = support_app.test_client()
    _sign_in(manager, "1")
    agents = manager.get("/admin/support/api/agents")
    assert agents.status_code == 200
    rating_agent = next(
        item for item in agents.json["agents"] if item["id"] == agent_id
    )
    assert rating_agent["resolved_conversations"] == 1
    assert rating_agent["average_rating"] == 5.0


def test_support_agent_can_transfer_chat_to_offline_admin_with_context(support_app):
    from app.models import SupportAuditEvent, SupportAgentPresence, SupportConversation

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    conversation_id = _start_chat(customer).json["conversation"]["id"]
    assert customer.post(f"/support/conversations/{conversation_id}/escalate").status_code == 201

    with support_app.app_context():
        owner = db.session.get(AdminUser, 1)
        owner.display_name = "Support Owner"
        agent = AdminUser(
            username="handoff-agent",
            email="handoff-agent@example.test",
            password_hash=generate_password_hash("test-password"),
            role="support_agent",
            active=True,
            display_name="Handoff Agent",
        )
        db.session.add(agent)
        db.session.flush()
        agent_id = agent.id
        now = datetime.utcnow()
        db.session.add_all(
            [
                SupportAgentPresence(admin_id=agent_id, status="available", heartbeat_at=now),
            ]
        )
        db.session.commit()

    agent_client = support_app.test_client()
    _sign_in(agent_client, str(agent_id))
    assert agent_client.post(
        f"/admin/support/api/conversations/{conversation_id}/claim"
    ).status_code == 200
    assert agent_client.post(
        f"/admin/support/api/conversations/{conversation_id}/internal-notes",
        json={"body": "Customer needs help checking an order."},
    ).status_code == 201

    available = agent_client.get("/admin/support/api/agents/available")
    assert available.status_code == 200
    owner_option = next(item for item in available.json["agents"] if item["id"] == 1)
    assert owner_option["role"] == "admin"
    assert owner_option["availability"] == "offline"
    transferred = agent_client.post(
        f"/admin/support/api/conversations/{conversation_id}/transfer",
        json={"agent_id": 1},
    )
    assert transferred.status_code == 200
    assert transferred.json["conversation"]["assigned"] == "Support Owner"
    assert transferred.json["conversation"]["topic"] == "orders"
    assert transferred.json["conversation"]["transfer"]["target_admin_id"] == 1
    assert transferred.json["conversation"]["transfer"]["actor_name"] == "Handoff Agent"
    assert transferred.json["conversation"]["transfer"]["target_name"] == "Support Owner"
    assert transferred.json["conversation"]["transfer"]["topic_label"] == "Orders"

    with support_app.app_context():
        conversation = SupportConversation.query.filter_by(public_id=conversation_id).first()
        audit_event = SupportAuditEvent.query.filter_by(
            conversation_id=conversation.id,
            event_type="conversation_transferred",
        ).first()
        assert audit_event is not None
        assert audit_event.actor_admin_id == agent_id
        assert audit_event.target_admin_id == 1

    owner_client = support_app.test_client()
    _sign_in(owner_client, "1")
    inbox = owner_client.get("/admin/support/api/conversations")
    assert inbox.status_code == 200
    assert any(
        item["id"] == conversation_id for item in inbox.json["conversations"]
    )
    history = owner_client.get(
        f"/admin/support/api/conversations/{conversation_id}/messages"
    )
    assert history.status_code == 200
    assert any(
        message["body"] == "Where is my order?"
        for message in history.json["messages"]
    )
    notes = owner_client.get(
        f"/admin/support/api/conversations/{conversation_id}/internal-notes"
    )
    assert notes.status_code == 200
    assert notes.json["notes"][0]["body"] == "Customer needs help checking an order."
    with support_app.app_context():
        assert db.session.get(SupportAgentPresence, 1) is None

    ended = owner_client.post(
        f"/admin/support/api/conversations/{conversation_id}/close"
    )
    assert ended.status_code == 200
    with support_app.app_context():
        presence = db.session.get(SupportAgentPresence, 1)
        assert presence.status == "available"


def test_agent_can_claim_waiting_conversation(support_app):
    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    created = _start_chat(
        client,
        topic="payments",
        first_name="Amina",
        last_name="Wanjiku",
        body="I need to confirm a payment.",
    )
    assert created.status_code == 201
    conversation_id = created.json["conversation"]["id"]
    assert client.post(
        f"/support/conversations/{conversation_id}/escalate"
    ).status_code == 201
    admin = support_app.test_client()
    _sign_in(admin, "1")

    response = admin.post(f"/admin/support/api/conversations/{conversation_id}/claim")

    assert response.status_code == 200
    assert response.json["conversation"]["status"] == "assigned"
    assert response.json["conversation"]["assigned"] == "support-owner"


def test_agent_presence_claims_queue_and_releases_chat_on_leave(support_app):
    from app.models import SupportAgentPresence, SupportConversation

    waiting_ids = []
    for email in ("queue-one@example.test", "queue-two@example.test"):
        customer = support_app.test_client()
        _sign_in_customer(customer, support_app, email=email)
        conversation_id = _start_chat(customer).json["conversation"]["id"]
        escalation = customer.post(f"/support/conversations/{conversation_id}/escalate")
        assert escalation.status_code == 201
        assert "queue" in escalation.json["bot_message"]["body"].lower()
        waiting_ids.append(conversation_id)

    with support_app.app_context():
        agent = AdminUser(
            username="queue-agent",
            email="queue-agent@example.test",
            password_hash=generate_password_hash("test-password"),
            role="support_agent",
            active=True,
            display_name="Queue Agent",
            email_verified_at=datetime.utcnow(),
        )
        db.session.add(agent)
        db.session.flush()
        agent_id = agent.id
        db.session.add(
            SupportAgentPresence(
                admin_id=agent_id,
                status="away",
                heartbeat_at=datetime.utcnow(),
            )
        )
        db.session.commit()

    agent_client = support_app.test_client()
    _sign_in(agent_client, str(agent_id))
    dashboard = agent_client.get("/admin/support/")
    assert dashboard.status_code == 302
    assert f"conversation={waiting_ids[0]}" in dashboard.location

    dashboard = agent_client.get(dashboard.location)
    assert dashboard.status_code == 200
    assert b'value="busy" selected' in dashboard.data
    cannot_accept_another = agent_client.post(
        "/admin/support/api/agent/presence",
        json={"status": "available"},
    )
    assert cannot_accept_another.status_code == 200
    assert cannot_accept_another.json["status"] == "busy"
    assert cannot_accept_another.json["message"]

    closed = agent_client.post(
        f"/admin/support/api/conversations/{waiting_ids[0]}/close"
    )
    assert closed.status_code == 200
    assert closed.json["agent_status"] == "busy"
    assert closed.json["next_conversation"]["id"] == waiting_ids[1]

    left = agent_client.post(
        "/admin/support/api/agent/presence",
        data={
            "status": "away",
            "release_active": "true",
        },
    )
    assert left.status_code == 200
    assert left.json["status"] == "away"
    assert left.json["released_conversations"] == 1
    with support_app.app_context():
        presence = db.session.get(SupportAgentPresence, agent_id)
        released = SupportConversation.query.filter_by(public_id=waiting_ids[1]).one()
        assert presence.status == "away"
        assert released.status == "waiting"
        assert released.assigned_admin_id is None

    available = agent_client.post(
        "/admin/support/api/agent/presence",
        json={"status": "available"},
    )
    assert available.status_code == 200
    assert available.json["status"] == "busy"
    assert available.json["assigned_conversation"]["id"] == waiting_ids[1]


def test_email_notification_failure_does_not_discard_support_chat(support_app, monkeypatch):
    from app.models import SupportConversation
    import app.support.routes as support_routes

    support_app.config["SUPPORT_EMAIL"] = "support@example.test"

    def fail_queue(*_args, **_kwargs):
        raise ValueError("email queue unavailable")

    monkeypatch.setattr(support_routes, "queue_email", fail_queue)
    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    created = _start_chat(
        client,
        topic="delivery",
        body="My delivery is late.",
    )
    conversation_id = created.json["conversation"]["id"]

    assert created.status_code == 201
    with support_app.app_context():
        conversation = SupportConversation.query.filter_by(
            public_id=conversation_id
        ).one()
        assert conversation.notification_status == "failed"
        assert len(conversation.messages) == 2


def test_support_bot_uses_live_product_inventory_and_remembers_product_context(support_app):
    from app.models import Category, Product, ProductVariant

    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    with support_app.app_context():
        category = Category(name="Accessories", slug="accessories")
        db.session.add(category)
        db.session.flush()
        product = Product(
            name="Ankle Socks",
            slug="ankle-socks",
            category_id=category.id,
            price_cents=9000,
            stock_quantity=20,
        )
        db.session.add(product)
        db.session.add(
            Product(
                name="Hair Bands",
                slug="hair-bands",
                category_id=category.id,
                price_cents=5000,
                stock_quantity=3,
            )
        )
        db.session.flush()
        db.session.add(
            ProductVariant(
                product_id=product.id,
                size="M",
                color="Black",
                price_cents=12500,
                stock_quantity=5,
                reserved_quantity=2,
            )
        )
        db.session.commit()

    started = _start_chat(client, topic="products", body="How much are socks?")
    assert started.status_code == 201
    response = started.json["bot_message"]["body"]
    assert "Ankle Socks" in response
    assert "KSh 125" in response
    assert "In stock (3)" in response
    assert "ankle-socks" in response

    conversation_id = started.json["conversation"]["id"]
    followup = client.post(
        f"/support/conversations/{conversation_id}/messages",
        json={
            "body": "Do you have black ones?",
            "client_message_id": str(uuid4()),
        },
    )
    assert followup.status_code == 201
    assert "M / Black" in followup.json["bot_message"]["body"]
    assert "in stock (3)" in followup.json["bot_message"]["body"]

    greeting = client.post(
        f"/support/conversations/{conversation_id}/messages",
        json={"body": "Hello", "client_message_id": str(uuid4())},
    )
    assert greeting.status_code == 201
    assert "Hi again, Amina! We were looking at Ankle Socks." in greeting.json["bot_message"]["body"]
    assert "Welcome to FityStores" not in greeting.json["bot_message"]["body"]

    cheaper = client.post(
        f"/support/conversations/{conversation_id}/messages",
        json={"body": "Do you have cheaper ones?", "client_message_id": str(uuid4())},
    )
    assert cheaper.status_code == 201
    assert "Hair Bands" in cheaper.json["bot_message"]["body"]
    assert "KSh 50" in cheaper.json["bot_message"]["body"]


def test_support_bot_answers_product_availability_before_listing_catalogue_matches(support_app):
    from app.models import Category, Product

    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    with support_app.app_context():
        hair_category = Category(name="Hair bonnets", slug="hair-bonnets")
        shoe_category = Category(name="Shoes", slug="shoes")
        db.session.add_all([hair_category, shoe_category])
        db.session.flush()
        db.session.add_all([
            Product(
                name="Satin Hair Bonnet",
                slug="satin-hair-bonnet",
                category_id=hair_category.id,
                price_cents=12000,
                stock_quantity=208,
            ),
            Product(
                name="Black Sneakers",
                slug="black-sneakers",
                category_id=shoe_category.id,
                price_cents=55000,
                stock_quantity=10,
            ),
            Product(
                name="Confort Shoes",
                slug="confort-shoes",
                category_id=shoe_category.id,
                price_cents=45000,
                stock_quantity=12,
            ),
        ])
        db.session.commit()

    bonnet_response = _start_chat(
        client,
        topic="general",
        body="Do you sell hair bonnets?",
    )
    assert bonnet_response.status_code == 201
    bonnet_answer = bonnet_response.json["bot_message"]["body"]
    assert "Yes, we do! Satin Hair Bonnet is currently in stock." in bonnet_answer
    assert "KSh 120" in bonnet_answer
    assert "In stock (208)" in bonnet_answer
    assert "Matching products from the current catalogue" not in bonnet_answer

    shoe_response = _start_chat(
        client,
        topic="general",
        body="Do you sell shoes?",
    )
    assert shoe_response.status_code == 201
    shoe_answer = shoe_response.json["bot_message"]["body"]
    assert "Yes, we do! Here are our current options for shoes;" in shoe_answer
    assert "Black Sneakers" in shoe_answer
    assert "KSh 550" in shoe_answer
    assert "In stock (10)" in shoe_answer
    assert "Confort Shoes" in shoe_answer
    assert "KSh 450" in shoe_answer
    assert "In stock (12)" in shoe_answer
    assert "Matching products from the current catalogue" not in shoe_answer


def test_support_bot_uses_delivery_settings_and_verifies_payment_status(support_app):
    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    with support_app.app_context():
        settings = ShopSettings.query.first()
        settings.delivery_area = "Othaya and nearby towns"
        settings.delivery_fee_cents = 25000
        db.session.commit()

    delivery = _start_chat(
        client,
        topic="delivery",
        body="How much is delivery and where do you deliver?",
    )
    assert delivery.status_code == 201
    delivery_answer = delivery.json["bot_message"]["body"]
    assert "Othaya and nearby towns" in delivery_answer
    assert "KSh 250" in delivery_answer

    payment_client = support_app.test_client()
    _sign_in_customer(payment_client, support_app, email="payments@example.test")
    payment = _start_chat(
        payment_client,
        topic="payments",
        body="Did my M-Pesa payment go through?",
    )
    assert payment.status_code == 201
    payment_answer = payment.json["bot_message"]["body"]
    assert "Please enter your order reference" in payment_answer
    assert "verify the order" in payment_answer
    assert "payment is confirmed only" not in payment_answer.lower()

    pending_client = support_app.test_client()
    _sign_in_customer(pending_client, support_app, email="pending-payment@example.test")
    pending = _start_chat(
        pending_client,
        topic="payments",
        body="Why is my payment pending?",
    )
    assert pending.status_code == 201
    assert "Please enter your order reference" in pending.json["bot_message"]["body"]


def test_support_bot_handles_conversation_bank_and_human_handover(support_app):
    client = support_app.test_client()
    _sign_in_customer(client, support_app)

    greeting = _start_chat(
        client,
        topic="general",
        body="Good morning",
    )
    assert greeting.status_code == 201
    assert greeting.json["bot_message"]["body"] == (
        "Good morning, Amina! Welcome to FityStores. How can I help?"
    )

    repeated = client.post(
        f"/support/conversations/{greeting.json['conversation']['id']}/messages",
        json={"body": "Hi", "client_message_id": str(uuid4())},
    )
    assert repeated.status_code == 201
    repeated_answer = repeated.json["bot_message"]["body"]
    assert "Hello again, Amina!" in repeated_answer
    assert "Welcome to FityStores" not in repeated_answer

    privacy_client = support_app.test_client()
    _sign_in_customer(
        privacy_client,
        support_app,
        email="privacy-question@example.test",
    )
    privacy = _start_chat(
        privacy_client,
        topic="general",
        body="Is my information safe?",
    )
    assert privacy.status_code == 201
    assert "/privacy" in privacy.json["bot_message"]["body"]
    assert "Never share" in privacy.json["bot_message"]["body"]

    handover_client = support_app.test_client()
    _sign_in_customer(
        handover_client,
        support_app,
        email="human-request@example.test",
    )
    initial_message_id = str(uuid4())
    handover = _start_chat(
        handover_client,
        topic="general",
        body="Can I talk to a person?",
        client_message_id=initial_message_id,
    )
    assert handover.status_code == 201
    assert handover.json["connect_to_agent"] is True
    assert "connect you with customer care" in (
        handover.json["bot_message"]["body"].lower()
    )

    queued = handover_client.post(
        f"/support/conversations/{handover.json['conversation']['id']}/escalate",
        json={"prior_customer_message_id": initial_message_id},
    )
    assert queued.status_code == 200
    assert queued.json["conversation"]["escalation_requested"] is True
    assert "customer care queue" in queued.json["bot_message"]["body"].lower()


def test_support_bot_explains_verified_account_and_failed_stk_behavior(support_app):
    account_client = support_app.test_client()
    _sign_in_customer(account_client, support_app)
    account_answer = _start_chat(
        account_client,
        topic="orders",
        body="Can I order without creating an account?",
    )
    assert account_answer.status_code == 201
    assert "verified email" in account_answer.json["bot_message"]["body"]
    address_answer = account_client.post(
        f"/support/conversations/{account_answer.json['conversation']['id']}/messages",
        json={
            "body": "How do I change my delivery address?",
            "client_message_id": str(uuid4()),
        },
    )
    assert address_answer.status_code == 201
    assert "available profile and order options" in (
        address_answer.json["bot_message"]["body"]
    )

    payment_client = support_app.test_client()
    _sign_in_customer(payment_client, support_app, email="failed-payment@example.test")
    payment_answer = _start_chat(
        payment_client,
        topic="payments",
        body="What if my M-Pesa STK payment fails?",
    )
    assert payment_answer.status_code == 201
    response = payment_answer.json["bot_message"]["body"].lower()
    assert "not a confirmed payment" in response
    assert "keep your cart" in response
    assert "don’t make another payment" in response


def test_support_bot_faq_manager_adds_and_matches_approved_answers(support_app):
    from app.models import SupportBotFAQ

    admin = support_app.test_client()
    _sign_in(admin, "1")
    page = admin.get("/admin/support/knowledge")
    assert page.status_code == 200
    assert b"Support bot knowledge" in page.data
    assert b'data-support-knowledge-dashboard' in page.data
    assert b'data-support-knowledge-target="support-knowledge-performance"' in page.data
    assert b'Daily bot activity' in page.data
    assert b'Average response time' in page.data
    assert b'data-initial-panel="support-knowledge-overview"' in page.data
    assert b'href="#support-knowledge-performance"' not in page.data

    created = admin.post(
        "/admin/support/knowledge/faq",
        data={
            "topic": "returns",
            "question": "Can I return a product?",
            "variations": "Can I return this item?",
            "keywords": "return, exchange",
            "answer": "Please follow the approved return policy.",
            "active": "1",
        },
    )
    assert created.status_code == 302

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    answer = _start_chat(
        customer,
        topic="returns",
        body="Can I return a product?",
    )
    assert answer.status_code == 201
    assert answer.json["bot_message"]["body"].endswith(
        "Please follow the approved return policy."
    )

    performance_page = admin.get("/admin/support/knowledge")
    assert performance_page.status_code == 200
    assert b'class="chart-line chart-interactions" d="M' in performance_page.data
    assert b'class="chart-line chart-approved" d="M' in performance_page.data

    with support_app.app_context():
        faq_id = SupportBotFAQ.query.one().id
    disabled = admin.post(
        f"/admin/support/knowledge/faq/{faq_id}",
        data={
            "topic": "returns",
            "question": "Can I return a product?",
            "variations": "Can I return this item?",
            "keywords": "return, exchange",
            "answer": "Please follow the approved return policy.",
        },
    )
    assert disabled.status_code == 302
    with support_app.app_context():
        assert db.session.get(SupportBotFAQ, faq_id).active is False

    next_customer = support_app.test_client()
    _sign_in_customer(next_customer, support_app, email="faq-disabled@example.test")
    default_answer = _start_chat(
        next_customer,
        topic="returns",
        body="Can I return a product?",
    )
    assert default_answer.status_code == 201
    assert "Please follow the approved return policy." not in default_answer.json["bot_message"]["body"]


def test_active_intents_reject_duplicate_canonical_questions(support_app):
    from app.models import SupportBotFAQ

    admin = support_app.test_client()
    _sign_in(admin, "1")
    first = admin.post(
        "/admin/support/knowledge/faq",
        data={
            "title": "Delivery tracking",
            "topic": "delivery",
            "question": "How do I track my delivery?",
            "answer": "Use the order page to follow delivery progress.",
            "status": "active",
        },
    )
    assert first.status_code == 302

    duplicate = admin.post(
        "/admin/support/knowledge/faq",
        data={
            "title": "Delivery progress",
            "topic": "delivery",
            "question": "Where can I see delivery progress?",
            "variations": "HOW DO I TRACK MY DELIVERY!!!",
            "answer": "Check the order page.",
            "status": "active",
        },
        follow_redirects=True,
    )
    assert duplicate.status_code == 200
    assert b"overlaps existing approved knowledge" in duplicate.data
    with support_app.app_context():
        assert SupportBotFAQ.query.count() == 1
        assert SupportBotFAQ.query.one().status == "active"


def test_ambiguous_intents_require_customer_selection_and_record_resolution(
    support_app,
):
    from app.models import SupportBotFAQ, SupportBotInteraction
    from app.services.support_bot_engine import (
        invalidate_knowledge_cache,
        retrieval_diagnostics,
        retrieve_knowledge,
    )

    with support_app.app_context():
        faqs = [
            SupportBotFAQ(
                title="Returns",
                topic="general",
                question="How do I return a product?",
                keywords="policy",
                answer="Returns follow the store return policy.",
                language="en",
                status="active",
                active=True,
            ),
            SupportBotFAQ(
                title="Delivery",
                topic="general",
                question="How do I track a delivery?",
                keywords="policy",
                answer="Delivery progress appears in your order page.",
                language="en",
                status="active",
                active=True,
            ),
        ]
        db.session.add_all(faqs)
        db.session.commit()
        faq_ids = [faq.id for faq in faqs]
        invalidate_knowledge_cache()
        retrieval = retrieve_knowledge("My policy question", "general")
        assert {
            match.faq_id for match in retrieval.ambiguous_matches
        } == set(faq_ids)
        diagnostics = retrieval_diagnostics("My policy question", "general")
        assert diagnostics["needs_clarification"] is True
        assert {
            match["id"] for match in diagnostics["clarification_candidates"]
        } == set(faq_ids)

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(
        customer,
        topic="general",
        body="My policy question",
    )
    assert started.status_code == 201
    assert {
        reply["selected_faq_id"] for reply in started.json["quick_replies"]
    } == set(faq_ids)

    selected_id = faq_ids[0]
    choice = next(
        reply
        for reply in started.json["quick_replies"]
        if reply["selected_faq_id"] == selected_id
    )
    response = customer.post(
        f"/support/conversations/{started.json['conversation']['id']}/messages",
        json={
            "body": choice["message"],
            "client_message_id": str(uuid4()),
            "selected_faq_id": selected_id,
        },
    )
    assert response.status_code == 201
    assert response.json["bot_message"]["body"].endswith(
        "Returns follow the store return policy."
    )
    with support_app.app_context():
        interaction = SupportBotInteraction.query.order_by(
            SupportBotInteraction.id.desc()
        ).first()
        assert interaction is not None
        assert interaction.resolved_faq_id == selected_id
        assert interaction.retrieved_faq_ids == [selected_id]


def test_support_bot_faq_csv_import_template_and_inactive_drafts(support_app, monkeypatch):
    from app.models import SupportBotFAQ
    import app.support.routes as support_routes

    admin = support_app.test_client()
    _sign_in(admin, "1")
    template = admin.get("/admin/support/knowledge/import/template.csv")
    assert template.status_code == 200
    assert template.mimetype == "text/csv"
    assert "attachment;" in template.headers["Content-Disposition"]
    assert template.get_data(as_text=True).strip().split(",") == list(_SUPPORT_FAQ_CSV_FIELDS)

    rows = [
        _support_faq_csv_row(
            "How much are the socks?",
            topic="products",
            answer="Exact answer from the uploaded file.\nSecond line stays unchanged.",
            variations="How much is one pair?;What is the socks price?",
            keywords="socks;price",
            language="en",
            priority="5",
            action="show_products",
        ),
        _support_faq_csv_row(
            "Do you deliver?",
            topic="delivery",
            answer="Use the delivery answer supplied by the store manager.",
            variations="Can you bring my order?;Do you offer delivery?",
            keywords="delivery;shipping",
            language="multi",
        ),
    ]
    preview = admin.post(
        "/admin/support/knowledge/import/preview",
        data={"faq_csv": (BytesIO(_support_faq_csv_text(rows).encode("utf-8")), "faqs.csv")},
        content_type="multipart/form-data",
    )
    assert preview.status_code == 200
    assert b'data-import-count="total_rows">2</dd>' in preview.data
    assert b'data-import-count="valid_entries">2</dd>' in preview.data
    assert b'data-import-count="duplicate_entries">0</dd>' in preview.data
    assert b'data-import-count="invalid_entries">0</dd>' in preview.data
    with support_app.app_context():
        assert SupportBotFAQ.query.count() == 0

    invalidations = []
    monkeypatch.setattr(
        support_routes,
        "invalidate_knowledge_cache",
        lambda: invalidations.append(True),
    )
    imported = admin.post(
        "/admin/support/knowledge/import/confirm",
        data={"import_token": _support_faq_import_token(preview)},
    )
    assert imported.status_code == 200
    assert b'data-import-count="imported_entries">2</dd>' in imported.data
    assert b"Imported 2 FAQs as drafts." in imported.data
    assert invalidations == [True]
    with support_app.app_context():
        faqs = SupportBotFAQ.query.order_by(SupportBotFAQ.question).all()
        assert len(faqs) == 2
        by_question = {faq.question: faq for faq in faqs}
        socks = by_question["How much are the socks?"]
        assert socks.answer == rows[0]["answer"]
        assert socks.variations == "How much is one pair?\nWhat is the socks price?"
        assert socks.keywords == "socks;price"
        assert socks.priority == 5
        assert socks.action_type == "show_products"
        assert socks.status == "draft"
        assert socks.active is False
        assert all(faq.status == "draft" and faq.active is False for faq in faqs)


def test_support_bot_faq_csv_import_accepts_legacy_eight_column_files(support_app):
    from app.models import SupportBotFAQ

    legacy_fields = _SUPPORT_FAQ_CSV_FIELDS[:-1]
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=legacy_fields)
    writer.writeheader()
    writer.writerow({
        "title": "Legacy FAQ",
        "topic": "general",
        "question": "Can I still upload my old FAQ file?",
        "variations": "",
        "keywords": "",
        "answer": "Yes, old files remain supported.",
        "language": "en",
        "priority": "0",
    })

    admin = support_app.test_client()
    _sign_in(admin, "1")
    preview = admin.post(
        "/admin/support/knowledge/import/preview",
        data={"faq_csv": (BytesIO(output.getvalue().encode("utf-8")), "legacy.csv")},
        content_type="multipart/form-data",
    )
    assert preview.status_code == 200
    assert b'data-import-count="valid_entries">1</dd>' in preview.data
    imported = admin.post(
        "/admin/support/knowledge/import/confirm",
        data={"import_token": _support_faq_import_token(preview)},
    )
    assert imported.status_code == 200
    with support_app.app_context():
        faq = SupportBotFAQ.query.one()
        assert faq.action_type == "answer_only"


def test_support_bot_faq_actions_use_existing_safe_chat_actions(support_app):
    from app.models import Category, Product, SupportBotFAQ
    from app.services.support_bot_engine import invalidate_knowledge_cache

    questions = {
        "show_products": "Can you show available products?",
        "verify_order": "Can I see my return request progress?",
        "connect_to_agent": "How do I read return instructions?",
        "call_support": "How do I find the return policy?",
    }
    with support_app.app_context():
        category = Category(name="Socks", slug="socks")
        db.session.add(category)
        db.session.flush()
        db.session.add(
            Product(
                name="Ankle Socks",
                slug="ankle-socks",
                category_id=category.id,
                price_cents=4000,
                stock_quantity=10,
            )
        )
        db.session.add_all(
            SupportBotFAQ(
                title=action,
                topic="products" if action == "show_products" else "returns",
                question=question,
                answer="Approved guidance for this question.",
                action_type=action,
                status="active",
                active=True,
            )
            for action, question in questions.items()
        )
        db.session.commit()
        invalidate_knowledge_cache()

    def ask(action, topic):
        client = support_app.test_client()
        _sign_in_customer(
            client,
            support_app,
            email=f"{action}@example.test",
        )
        return _start_chat(client, topic=topic, body=questions[action])

    products = ask("show_products", "products")
    assert products.status_code == 201
    assert [card["name"] for card in products.json["bot_message"]["product_cards"]] == [
        "Ankle Socks"
    ]

    order_lookup = ask("verify_order", "returns")
    assert order_lookup.status_code == 201
    assert "Please enter your order reference." in (
        order_lookup.json["bot_message"]["body"]
    )
    assert "Private Tracking Code" not in order_lookup.json["bot_message"]["body"]

    handoff = ask("connect_to_agent", "returns")
    assert handoff.status_code == 201
    assert "connect you with customer care" in (
        handoff.json["bot_message"]["body"].lower()
    )
    assert any(reply.get("action") == "escalate" for reply in handoff.json["quick_replies"])

    call_support = ask("call_support", "returns")
    assert call_support.status_code == 201
    assert call_support.json["bot_message"]["support_call_url"].startswith("tel:+")


def test_support_bot_faq_csv_preview_skips_existing_and_uploaded_duplicates(support_app):
    import hashlib

    from app.models import SupportBotFAQ, SupportBotUnknownQuestion

    with support_app.app_context():
        existing = SupportBotFAQ(
            title="Verified location",
            topic="general",
            question="Where are you located?",
            answer="Existing verified answer.",
            status="active",
            active=True,
        )
        unknown = SupportBotUnknownQuestion(
            question_hash=hashlib.sha256(b"where is my order").hexdigest(),
            question="Where is my order?",
            occurrences=3,
        )
        db.session.add_all([existing, unknown])
        db.session.commit()
        existing_id = existing.id
        unknown_id = unknown.id

    rows = [
        _support_faq_csv_row(
            "WHERE ARE YOU LOCATED?",
            topic="general",
            answer="This must not replace the existing answer.",
        ),
        _support_faq_csv_row(
            "Can I collect my order?",
            topic="orders",
            answer="The answer supplied for the new question.",
        ),
        _support_faq_csv_row(
            " can i COLLECT my order? ",
            topic="orders",
            answer="Duplicate wording must be skipped.",
        ),
    ]
    admin = support_app.test_client()
    _sign_in(admin, "1")
    preview = admin.post(
        "/admin/support/knowledge/import/preview",
        data={"faq_csv": (BytesIO(_support_faq_csv_text(rows).encode("utf-8")), "dupes.csv")},
        content_type="multipart/form-data",
    )
    assert preview.status_code == 200
    assert b'data-import-count="total_rows">3</dd>' in preview.data
    assert b'data-import-count="valid_entries">1</dd>' in preview.data
    assert b'data-import-count="duplicate_entries">2</dd>' in preview.data
    assert b"An FAQ with this question already exists." in preview.data
    assert b"Duplicate of the valid question in CSV row 3." in preview.data

    token = _support_faq_import_token(preview)
    imported = admin.post(
        "/admin/support/knowledge/import/confirm",
        data={"import_token": token},
    )
    assert imported.status_code == 200
    assert b'data-import-count="imported_entries">1</dd>' in imported.data

    replayed = admin.post(
        "/admin/support/knowledge/import/confirm",
        data={"import_token": token},
    )
    assert replayed.status_code == 200
    assert b'data-import-count="imported_entries">0</dd>' in replayed.data
    with support_app.app_context():
        assert SupportBotFAQ.query.count() == 2
        existing = db.session.get(SupportBotFAQ, existing_id)
        assert existing.answer == "Existing verified answer."
        assert existing.status == "active"
        assert existing.active is True
        unknown = db.session.get(SupportBotUnknownQuestion, unknown_id)
        assert unknown.question == "Where is my order?"
        assert unknown.occurrences == 3


def test_support_bot_faq_csv_preview_reports_invalid_topic_and_missing_fields(support_app):
    rows = [
        _support_faq_csv_row(
            "Where is the store?",
            topic="not-a-support-topic",
            answer="Provided answer.",
        ),
        _support_faq_csv_row("", topic="products", answer="Provided answer."),
        _support_faq_csv_row(
            "Is this available?",
            topic="products",
            answer="",
        ),
        _support_faq_csv_row(
            "Can you show this product?",
            topic="products",
            action="run_code",
        ),
    ]
    admin = support_app.test_client()
    _sign_in(admin, "1")
    response = admin.post(
        "/admin/support/knowledge/import/preview",
        data={"faq_csv": (BytesIO(_support_faq_csv_text(rows).encode("utf-8")), "invalid.csv")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    assert b'data-import-count="total_rows">4</dd>' in response.data
    assert b'data-import-count="valid_entries">0</dd>' in response.data
    assert b'data-import-count="invalid_entries">4</dd>' in response.data
    assert b"Topic must be one of:" in response.data
    assert b"Question must contain 1" in response.data
    assert b"Answer must contain 1" in response.data
    assert b"Action must be one of the supported FAQ actions." in response.data
    assert b'name="import_token"' not in response.data


def test_support_bot_faq_csv_upload_handles_encoding_malformed_and_oversized_files(support_app):
    from app.support.routes import _SUPPORT_FAQ_CSV_FIELDS, _SUPPORT_FAQ_CSV_MAX_BYTES

    admin = support_app.test_client()
    _sign_in(admin, "1")
    malformed_csv = (
        ",".join(_SUPPORT_FAQ_CSV_FIELDS)
        + '\n"unclosed,products,Question,,keywords,Answer,en,0'
    ).encode("utf-8")
    cases = [
        (b"\xff\xfe\xfa", "encoding.csv", b"CSV must use UTF-8"),
        (malformed_csv, "malformed.csv", b"Malformed CSV"),
        (b"x" * (_SUPPORT_FAQ_CSV_MAX_BYTES + 1), "large.csv", b"limited to 256 KiB"),
    ]
    for data, filename, expected_message in cases:
        response = admin.post(
            "/admin/support/knowledge/import/preview",
            data={"faq_csv": (BytesIO(data), filename)},
            content_type="multipart/form-data",
        )
        assert response.status_code == 200
        assert expected_message in response.data


def test_support_bot_faq_csv_import_requires_manager_authentication_and_csrf(support_app):
    from app.models import AdminUser

    anonymous = support_app.test_client()
    assert anonymous.get("/admin/support/knowledge/import/template.csv").status_code == 302
    assert anonymous.post("/admin/support/knowledge/import/preview").status_code == 302

    with support_app.app_context():
        agent = AdminUser(
            username="faq-csv-agent",
            password_hash=generate_password_hash("test-password"),
            role="support_agent",
        )
        db.session.add(agent)
        db.session.commit()
        agent_id = agent.id
    support_agent = support_app.test_client()
    _sign_in(support_agent, str(agent_id))
    assert support_agent.get("/admin/support/knowledge/import/template.csv").status_code == 403

    support_app.config["WTF_CSRF_ENABLED"] = True
    admin = support_app.test_client()
    _sign_in(admin, "1")
    page = admin.get("/admin/support/knowledge")
    assert page.status_code == 200
    assert b'name="csrf_token"' in page.data
    rejected = admin.post(
        "/admin/support/knowledge/import/preview",
        data={"faq_csv": (BytesIO(_support_faq_csv_text([]).encode("utf-8")), "no-token.csv")},
        content_type="multipart/form-data",
    )
    assert rejected.status_code == 400


def test_support_bot_faq_csv_import_rolls_back_the_whole_batch_on_database_failure(
    support_app, monkeypatch
):
    from sqlalchemy import event
    from sqlalchemy.exc import SQLAlchemyError

    from app.models import SupportBotFAQ
    import app.support.routes as support_routes

    rows = [
        _support_faq_csv_row("First entry", topic="general"),
        _support_faq_csv_row("Trigger database failure", topic="general"),
    ]
    admin = support_app.test_client()
    _sign_in(admin, "1")
    preview = admin.post(
        "/admin/support/knowledge/import/preview",
        data={"faq_csv": (BytesIO(_support_faq_csv_text(rows).encode("utf-8")), "rollback.csv")},
        content_type="multipart/form-data",
    )
    token = _support_faq_import_token(preview)
    invalidations = []
    monkeypatch.setattr(
        support_routes,
        "invalidate_knowledge_cache",
        lambda: invalidations.append(True),
    )

    def fail_after_insert(_mapper, _connection, target):
        if target.question == "Trigger database failure":
            raise SQLAlchemyError("forced test failure")

    event.listen(SupportBotFAQ, "after_insert", fail_after_insert)
    try:
        response = admin.post(
            "/admin/support/knowledge/import/confirm",
            data={"import_token": token},
        )
    finally:
        event.remove(SupportBotFAQ, "after_insert", fail_after_insert)

    assert response.status_code == 200
    assert b"entire batch was rolled back" in response.data
    assert b"Successfully imported" in response.data
    assert invalidations == []
    with support_app.app_context():
        assert SupportBotFAQ.query.count() == 0


def test_support_bot_retrieves_multilingual_faq_and_records_interaction(support_app):
    from app.models import SupportBotFAQ, SupportBotInteraction
    from app.services.support_bot_engine import invalidate_knowledge_cache

    with support_app.app_context():
        faq = SupportBotFAQ(
            title="Store location",
            topic="general",
            question="Where is the store located?",
            variations="Mko wapi?\nWhere can I find the store?",
            keywords="location, shop",
            answer="Customer care can confirm the current store location.",
            language="sheng",
            status="active",
            active=True,
        )
        db.session.add(faq)
        db.session.commit()
        faq_id = faq.id
        invalidate_knowledge_cache()

    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    started = _start_chat(client, topic="general", body="Mko wapi?")
    assert started.status_code == 201
    assert "Customer care can confirm the current store location." in (
        started.json["bot_message"]["body"]
    )

    with support_app.app_context():
        interaction = SupportBotInteraction.query.one()
        assert interaction.retrieved_faq_ids == [faq_id]
        assert interaction.response_source == "approved_knowledge"
        assert interaction.language == "sheng"
        assert 0 <= interaction.confidence <= 1
        assert interaction.latency_ms >= 0


def test_support_bot_multilingual_evaluation_cases(support_app):
    from app.models import SupportBotFAQ
    from app.services.support_bot_engine import (
        invalidate_knowledge_cache,
        retrieval_diagnostics,
    )

    cases = (
        {
            "topic": "payments",
            "language": "en",
            "question": "Can I pay using M-Pesa?",
            "faq_question": "Do you accept M-Pesa?",
        },
        {
            "topic": "products",
            "language": "sw",
            "question": "Bei gani ya socks?",
            "faq_question": "How much are the socks?",
        },
        {
            "topic": "delivery",
            "language": "sheng",
            "question": "Mna deliver?",
            "faq_question": "Do you offer delivery?",
        },
    )
    with support_app.app_context():
        db.session.add_all(
            [
                SupportBotFAQ(
                    title=case["faq_question"],
                    topic=case["topic"],
                    question=case["faq_question"],
                    variations=case["question"],
                    keywords=case["topic"],
                    answer=f"Approved answer for {case['topic']}.",
                    language=case["language"],
                    status="active",
                    active=True,
                )
                for case in cases
            ]
        )
        db.session.commit()
        invalidate_knowledge_cache()

        for case in cases:
            result = retrieval_diagnostics(case["question"], case["topic"])
            assert result["language"] == case["language"]
            assert result["matches"][0]["question"] == case["faq_question"]
            assert result["intent"] == case["topic"]
            assert result["answer"] == f"Approved answer for {case['topic']}."


def test_support_bot_composes_three_and_five_intents_from_one_message(support_app):
    from app.models import SupportBotInteraction

    entries = [
        {
            "title": "Gift vouchers",
            "question": "How do I redeem a gift voucher?",
            "answer": "Enter the voucher code at checkout.",
        },
        {
            "title": "Gift wrapping",
            "question": "Can you wrap my order as a gift?",
            "answer": "Gift wrapping is available at checkout.",
        },
        {
            "title": "Product care",
            "question": "Where can I find the product care guide?",
            "answer": "The care guide is on each product page.",
        },
        {
            "title": "Referral rewards",
            "question": "How does the referral reward work?",
            "answer": "Referral rewards are credited after the referred order qualifies.",
        },
        {
            "title": "Reusable packaging",
            "question": "Do you offer reusable packaging?",
            "answer": "Reusable packaging is available for selected products.",
        },
        {
            "title": "Gift notes",
            "question": "Can I add a gift note to my order?",
            "answer": "Add your gift note in the order notes at checkout.",
        },
    ]
    faq_ids = _seed_active_support_faqs(support_app, entries)
    messages = (
        (
            "How do I redeem a gift voucher?; Can you wrap my order as a gift?; "
            "Where can I find the product care guide?",
            entries[:3],
        ),
        (
            "How does the referral reward work?; Do you offer reusable packaging?; "
            "Can I add a gift note to my order?; Can you wrap my order as a gift?; "
            "Where can I find the product care guide?",
            entries[1:],
        ),
    )

    for index, (message, expected_entries) in enumerate(messages):
        customer = support_app.test_client()
        _sign_in_customer(
            customer,
            support_app,
            email=f"multi-intent-{index}@example.test",
        )
        started = _start_chat(customer, topic="general", body=message)
        assert started.status_code == 201
        answer = started.json["bot_message"]["body"]
        for entry in expected_entries:
            assert entry["answer"] in answer

        with support_app.app_context():
            interaction = SupportBotInteraction.query.order_by(
                SupportBotInteraction.id.desc()
            ).first()
            details = interaction.resolution_details
            assert len(details["items"]) == len(expected_entries)
            assert set(interaction.retrieved_faq_ids) == {
                faq_ids[entry["question"]]
                for entry in expected_entries
            }
            assert all(
                item["resolved_intents"]
                for item in details["items"]
            )


def test_support_bot_deduplicates_repeated_needs_and_keeps_partial_answers(support_app):
    from app.models import SupportBotInteraction, SupportBotUnknownQuestion

    known_question = "How do I redeem a gift voucher?"
    known_answer = "Enter the voucher code at checkout."
    _seed_active_support_faqs(
        support_app,
        [
            {
                "title": "Gift vouchers",
                "question": known_question,
                "answer": known_answer,
            }
        ],
    )
    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    message = (
        f"{known_question}; {known_question}; "
        "Do you sponsor local community events?"
    )
    started = _start_chat(customer, topic="general", body=message)

    assert started.status_code == 201
    answer = started.json["bot_message"]["body"]
    assert answer.count(known_answer) == 1
    assert "I couldn’t confirm this part yet" in answer
    assert "Do you sponsor local community events?" in answer
    with support_app.app_context():
        interaction = SupportBotInteraction.query.one()
        details = interaction.resolution_details
        assert len(details["items"]) == 3
        assert details["items"][1]["reason"] == "duplicate_segment"
        assert details["items"][1]["duplicate_of"] == 0
        assert details["items"][2]["unresolved"] is True
        assert details["items"][2]["reason"] == "unknown_question"
        unknown = SupportBotUnknownQuestion.query.one()
        assert "Do you sponsor local community events?" in unknown.question


def test_support_bot_handles_informal_typos_and_missing_punctuation(support_app):
    from app.models import SupportBotInteraction
    from app.services.support_bot_engine import segment_customer_message

    return_answer = "Returns can be requested within 14 days."
    wrapping_answer = "Gift wrapping is available at checkout."
    _seed_active_support_faqs(
        support_app,
        [
            {
                "title": "Returns",
                "question": "How do I return a product?",
                "answer": return_answer,
            },
            {
                "title": "Gift wrapping",
                "question": "Can you wrap my order as a gift?",
                "answer": wrapping_answer,
            },
        ],
    )
    informal_segments = segment_customer_message(
        "Mna deliver to Rongai, bei gani?"
    )
    assert len(informal_segments) == 2
    assert segment_customer_message(
        "I want to know what your delivery costs."
    ) == ("I want to know what your delivery costs.",)
    assert segment_customer_message("How much does it cost?") == (
        "How much does it cost?",
    )
    assert len(
        segment_customer_message(
            "; ".join(["How do I return a product?"] * 12)
        )
    ) == 8

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(
        customer,
        topic="general",
        body=(
            "How do I retun a product and can you wrap my order as a gift"
        ),
    )

    assert started.status_code == 201
    answer = started.json["bot_message"]["body"]
    assert return_answer in answer
    assert wrapping_answer in answer
    with support_app.app_context():
        interaction = SupportBotInteraction.query.one()
        assert len(interaction.resolution_details["items"]) == 2


def test_support_bot_uses_live_product_data_inside_multi_intent_reply(support_app):
    from app.models import Category, Product, SupportBotInteraction

    _seed_active_support_faqs(
        support_app,
        [
            {
                "title": "Gift vouchers",
                "question": "How do I redeem a gift voucher?",
                "answer": "Enter the voucher code at checkout.",
            }
        ],
    )
    with support_app.app_context():
        category = Category(name="Accessories", slug="accessories")
        db.session.add(category)
        db.session.flush()
        db.session.add(
            Product(
                name="Ankle Socks",
                slug="ankle-socks",
                category_id=category.id,
                price_cents=9000,
                stock_quantity=7,
            )
        )
        db.session.commit()

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(
        customer,
        topic="general",
        body="Show me Ankle Socks and how do I redeem a gift voucher?",
    )

    assert started.status_code == 201
    answer = started.json["bot_message"]["body"]
    assert "Ankle Socks" in answer
    assert "KSh 90" in answer
    assert "Enter the voucher code at checkout." in answer
    assert started.json["bot_message"]["product_cards"][0]["name"] == "Ankle Socks"
    with support_app.app_context():
        interaction = SupportBotInteraction.query.one()
        details = interaction.resolution_details
        assert "product_catalogue" in interaction.live_data_sources
        assert any(
            "product_catalogue" in item["live_data_sources"]
            for item in details["items"]
        )

    followup_customer = support_app.test_client()
    _sign_in_customer(
        followup_customer,
        support_app,
        email="multi-product-context@example.test",
    )
    followup = _start_chat(
        followup_customer,
        topic="general",
        body="Show me Ankle Socks and how much is it?",
    )
    assert followup.status_code == 201
    assert "KSh 90" in followup.json["bot_message"]["body"]
    with support_app.app_context():
        interaction = SupportBotInteraction.query.order_by(
            SupportBotInteraction.id.desc()
        ).first()
        second_need = interaction.resolution_details["items"][1]
        assert second_need["context_used"] is True
        assert second_need["context_segments"] == ["Show me Ankle Socks"]


def test_multi_intent_order_lookup_keeps_existing_verification_gate(support_app):
    _seed_active_support_faqs(
        support_app,
        [
            {
                "title": "Gift vouchers",
                "question": "How do I redeem a gift voucher?",
                "answer": "Enter the voucher code at checkout.",
            }
        ],
    )
    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(
        customer,
        topic="general",
        body=(
            "Where is my order and how do I redeem a gift voucher?"
        ),
    )

    assert started.status_code == 201
    answer = started.json["bot_message"]["body"]
    assert "Please enter your order reference" in answer
    assert "verify the order" in answer
    assert "Enter the voucher code at checkout." in answer
    assert "Order Reference:" not in answer
    assert "Private Tracking Code:" not in answer


def test_paid_but_not_received_message_stays_one_order_issue(support_app):
    from app.services.support_bot_engine import segment_customer_message

    message = (
        "Bro I paid for products but ive not received them what wrong"
    )
    assert segment_customer_message(message) == (message,)

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(customer, topic="general", body="Hi")
    assert started.status_code == 201
    conversation_id = started.json["conversation"]["id"]

    replied = _reply_to_chat(customer, conversation_id, message)
    assert replied.status_code == 201
    answer = replied.json["bot_message"]["body"]
    assert "verify the order" in answer.lower()
    assert "Please enter your order reference" in answer
    assert "couldn’t confirm this part yet" not in answer
    assert "what wrong" not in answer.lower()
    # This is a single order-lookup intent, so multi-intent diagnostics
    # are intentionally not required for this interaction.


def test_multi_intent_conflict_is_limited_to_its_segment(support_app):
    from app.models import (
        SupportBotFAQ,
        SupportBotInteraction,
        SupportBotKnowledgeRelationship,
    )
    from app.services.support_bot_engine import invalidate_knowledge_cache

    conflict_question = "How do I redeem a gift voucher?"
    with support_app.app_context():
        conflicting_faqs = [
            SupportBotFAQ(
                title="Gift voucher policy A",
                topic="general",
                question=conflict_question,
                answer="Use the voucher at checkout.",
                language="en",
                status="active",
                active=True,
            ),
            SupportBotFAQ(
                title="Gift voucher policy B",
                topic="general",
                question=conflict_question,
                answer="Contact customer care before using the voucher.",
                language="en",
                status="active",
                active=True,
            ),
        ]
        gift_wrapping_faq = SupportBotFAQ(
            title="Gift wrapping",
            topic="general",
            question="Can you wrap my order as a gift?",
            answer="Gift wrapping is available at checkout.",
            language="en",
            status="active",
            active=True,
        )
        db.session.add_all([*conflicting_faqs, gift_wrapping_faq])
        db.session.flush()
        db.session.add(
            SupportBotKnowledgeRelationship(
                source_faq_id=conflicting_faqs[0].id,
                target_faq_id=conflicting_faqs[1].id,
                relationship_type="contradicts",
            )
        )
        db.session.commit()
        invalidate_knowledge_cache()

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(
        customer,
        topic="general",
        body=f"{conflict_question}; Can you wrap my order as a gift?",
    )

    assert started.status_code == 201
    answer = started.json["bot_message"]["body"]
    assert "conflicting approved information" in answer
    assert "Gift wrapping is available at checkout." in answer
    with support_app.app_context():
        interaction = SupportBotInteraction.query.one()
        first_need, second_need = interaction.resolution_details["items"]
        assert first_need["reason"] == "conflicting_approved_knowledge"
        assert first_need["unresolved"] is True
        assert second_need["unresolved"] is False


def test_multi_intent_diagnostics_are_redacted_for_knowledge_trainers(support_app):
    from app.models import SupportBotInteraction, SupportBotKnowledgeAudit

    faq_question = "How do I redeem a gift voucher?"
    _seed_active_support_faqs(
        support_app,
        [
            {
                "title": "Gift vouchers",
                "question": faq_question,
                "answer": "Enter the voucher code at checkout.",
            }
        ],
    )
    with support_app.app_context():
        trainer = AdminUser(
            username="knowledge-trainer",
            password_hash=generate_password_hash("trainer-password"),
            role="support_agent",
            support_knowledge_only=True,
        )
        db.session.add(trainer)
        db.session.commit()
        trainer_id = trainer.id

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(
        customer,
        topic="general",
        body=(
            f"{faq_question}; Do you sponsor local events? "
            "Email private@example.test and call 0712345678"
        ),
    )
    assert started.status_code == 201
    conversation_id = started.json["conversation"]["id"]
    with support_app.app_context():
        interaction = SupportBotInteraction.query.one()
        interaction_id = interaction.id
        details = interaction.resolution_details
        assert "private@example.test" not in details["original_message"]
        assert "0712345678" not in details["original_message"]
        assert "[email]" in details["original_message"]
        assert "[phone]" in details["original_message"]

    trainer_client = support_app.test_client()
    _sign_in(trainer_client, str(trainer_id))
    page = trainer_client.get("/admin/support/knowledge")
    assert page.status_code == 200
    assert b"Message understanding" in page.data
    assert b"Gift vouchers" in page.data
    assert b"private@example.test" not in page.data
    assert b"0712345678" not in page.data
    assert b"[email]" in page.data
    assert b"[phone]" in page.data
    assert b"/admin/support/conversations/" not in page.data
    assert trainer_client.get(
        f"/admin/support/api/conversations/{conversation_id}"
    ).status_code == 403

    candidate_id = details["items"][0]["candidate_matches"][0]["id"]
    proposed = trainer_client.post(
        f"/admin/support/knowledge/interaction/{interaction_id}/variation",
        data={"segment_index": "0", "faq_id": str(candidate_id)},
    )
    assert proposed.status_code == 302
    issue = trainer_client.post(
        f"/admin/support/knowledge/interaction/{interaction_id}/mapping-issue",
        data={
            "segment_index": "0",
            "faq_id": str(candidate_id),
            "reason": "Trainer requests a manager review.",
        },
    )
    assert issue.status_code == 302
    with support_app.app_context():
        from app.models import SupportBotFAQVariation

        variation = SupportBotFAQVariation.query.one()
        assert variation.status == "draft"
        assert {
            event.event_type for event in SupportBotKnowledgeAudit.query.all()
        } >= {
            "variation_suggested",
            "intent_mapping_marked_incorrect",
        }

    manager = support_app.test_client()
    _sign_in(manager, "1")
    approved = manager.post(
        f"/admin/support/knowledge/variation/{variation.id}/approve",
    )
    assert approved.status_code == 302
    with support_app.app_context():
        assert SupportBotFAQVariation.query.one().status == "active"


def test_knowledge_live_preview_shows_matches_and_unanswered_occurrences(support_app):
    import hashlib

    from app.models import SupportBotFAQ, SupportBotUnknownQuestion

    with support_app.app_context():
        active_faq = SupportBotFAQ(
            title="Order tracking",
            topic="orders",
            question="How do I track my order?",
            variations="Where do I track my parcel?",
            keywords="tracking, parcel",
            answer="Check your order history for tracking updates.",
            status="active",
            active=True,
        )
        draft_faq = SupportBotFAQ(
            title="Finding a package",
            topic="orders",
            question="Where do I track my package?",
            answer="Use your order history to check its status.",
            status="draft",
            active=False,
        )
        current_unknown = SupportBotUnknownQuestion(
            question_hash=hashlib.sha256(b"current tracking question").hexdigest(),
            question="Where do I track my parcel?",
            occurrences=12,
        )
        similar_unknown = SupportBotUnknownQuestion(
            question_hash=hashlib.sha256(b"similar package question").hexdigest(),
            question="Where do I track my package?",
            occurrences=4,
        )
        trainer = AdminUser(
            username="preview-trainer",
            password_hash=generate_password_hash("trainer-password"),
            role="support_agent",
            support_knowledge_only=True,
        )
        db.session.add_all(
            [
                active_faq,
                draft_faq,
                current_unknown,
                similar_unknown,
                trainer,
            ]
        )
        db.session.commit()
        active_faq_id = active_faq.id
        draft_faq_id = draft_faq.id
        current_unknown_id = current_unknown.id
        similar_unknown_id = similar_unknown.id
        trainer_id = trainer.id

    trainer_client = support_app.test_client()
    _sign_in(trainer_client, str(trainer_id))
    preview = trainer_client.post(
        "/admin/support/knowledge/preview",
        json={
            "question": "Where do I track my parcel?",
            "keywords": "parcel",
            "answer": "Check your order history for tracking updates.",
            "unknown_id": str(current_unknown_id),
        },
    )

    assert preview.status_code == 200
    faq_matches = preview.json["faq_matches"]
    active_match = next(match for match in faq_matches if match["id"] == active_faq_id)
    draft_match = next(match for match in faq_matches if match["id"] == draft_faq_id)
    assert active_match["exact_duplicate"] is True
    assert "Keyword overlap" in active_match["signals"]
    assert "Similar answer" in active_match["signals"]
    assert draft_match["status"] == "draft"
    unanswered_matches = preview.json["unanswered_matches"]
    assert [match["id"] for match in unanswered_matches] == [similar_unknown_id]
    assert unanswered_matches[0]["occurrences"] == 4

    conflict_preview = trainer_client.post(
        "/admin/support/knowledge/preview",
        json={
            "question": "Where do I track my parcel?",
            "answer": "Call support to ask where your parcel is.",
            "unknown_id": str(current_unknown_id),
        },
    )
    assert conflict_preview.status_code == 200
    active_match = next(
        match for match in conflict_preview.json["faq_matches"]
        if match["id"] == active_faq_id
    )
    assert active_match["potential_conflict"] is True

    workspace = trainer_client.get("/admin/support/knowledge")
    assert workspace.status_code == 200
    assert b"data-support-knowledge-live-preview" in workspace.data


def test_knowledge_trainer_can_create_redacted_training_draft_and_feedback(support_app):
    from app.models import (
        SupportBotInteraction,
        SupportBotMessageFeedback,
        SupportBotFAQ,
    )

    with support_app.app_context():
        trainer = AdminUser(
            username="review-trainer",
            password_hash=generate_password_hash("trainer-password"),
            role="support_agent",
            support_knowledge_only=True,
        )
        db.session.add(trainer)
        db.session.commit()
        trainer_id = trainer.id

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(
        customer,
        topic="general",
        body=(
            "Do you offer monogramming? Email private@example.test "
            "and call 0712345678"
        ),
    )
    assert started.status_code == 201
    with support_app.app_context():
        interaction = SupportBotInteraction.query.one()
        interaction_id = interaction.id
        bot_message_id = interaction.bot_message_id

    trainer_client = support_app.test_client()
    _sign_in(trainer_client, str(trainer_id))
    page = trainer_client.get("/admin/support/knowledge")
    assert page.status_code == 200
    assert b"private@example.test" not in page.data
    assert b"0712345678" not in page.data
    assert b"Create redacted training draft" in page.data
    assert b"Review label" in page.data
    assert b'action="/admin/logout"' in page.data
    assert b'name="csrf_token"' in page.data
    header_tools = re.search(
        rb'<details class="support-knowledge-topbar-tools">(.*?)</details>',
        page.data,
        re.DOTALL,
    )
    assert header_tools is not None
    for trainer_panel in (
        b'support-knowledge-overview',
        b'support-knowledge-faq-library',
        b'support-knowledge-unanswered',
        b'support-knowledge-performance',
        b'support-knowledge-review',
        b'support-knowledge-playground',
    ):
        assert trainer_panel in page.data
        assert trainer_panel in header_tools.group(1)
    assert b"REVIEW &amp; TOOLS" in page.data

    trained = trainer_client.post(
        f"/admin/support/knowledge/interaction/{interaction_id}/train",
        data={
            "title": "Contact private@example.test",
            "topic": "general",
            "question": "Can I request monogramming? private@example.test 0712345678",
            "answer": "Email private@example.test or call 0712345678.",
            "action_type": "answer_only",
        },
    )
    assert trained.status_code == 302
    feedback = trainer_client.post(
        f"/admin/support/knowledge/feedback/{bot_message_id}",
        data={
            "label": "missing_information",
            "notes": "Follow up with private@example.test or 0712345678.",
        },
    )
    assert feedback.status_code == 302

    with support_app.app_context():
        draft = SupportBotFAQ.query.filter_by(
            created_by_admin_id=trainer_id
        ).one()
        assert draft.status == "draft"
        assert draft.active is False
        assert "private@example.test" not in draft.question + draft.answer + draft.title
        assert "0712345678" not in draft.question + draft.answer + draft.title
        assert "[email redacted]" in draft.question
        assert "[phone redacted]" in draft.question
        stored_feedback = SupportBotMessageFeedback.query.filter_by(
            message_id=bot_message_id
        ).one()
        assert stored_feedback.label == "missing_information"
        assert "private@example.test" not in stored_feedback.notes
        assert "0712345678" not in stored_feedback.notes

    signed_out = trainer_client.post("/admin/logout")
    assert signed_out.status_code == 302
    assert signed_out.headers["Location"] == "/support/login"
    assert trainer_client.get("/admin/support/knowledge").status_code == 302


def test_multi_intent_chat_works_before_diagnostics_migration(support_app):
    from sqlalchemy import inspect, text

    from app.models import SupportBotInteraction

    _seed_active_support_faqs(
        support_app,
        [
            {
                "title": "Gift vouchers",
                "question": "How do I redeem a gift voucher?",
                "answer": "Enter the voucher code at checkout.",
            },
            {
                "title": "Gift wrapping",
                "question": "Can you wrap my order as a gift?",
                "answer": "Gift wrapping is available at checkout.",
            },
        ],
    )
    with support_app.app_context():
        db.session.execute(
            text(
                "ALTER TABLE support_bot_interaction "
                "DROP COLUMN resolution_details"
            )
        )
        db.session.commit()
        assert "resolution_details" not in {
            column["name"]
            for column in inspect(db.engine).get_columns(
                "support_bot_interaction"
            )
        }

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(
        customer,
        topic="general",
        body=(
            "How do I redeem a gift voucher?; "
            "Can you wrap my order as a gift?"
        ),
    )

    assert started.status_code == 201
    assert "Enter the voucher code at checkout." in started.json["bot_message"]["body"]
    assert "Gift wrapping is available at checkout." in started.json["bot_message"]["body"]
    with support_app.app_context():
        interaction_count = db.session.execute(
            text("SELECT COUNT(*) FROM support_bot_interaction")
        ).scalar_one()
        assert interaction_count == 1


def test_support_bot_unknown_questions_can_be_converted_and_merged(support_app):
    import hashlib

    from app.models import SupportBotFAQ, SupportBotUnknownQuestion

    with support_app.app_context():
        first = SupportBotUnknownQuestion(
            question_hash=hashlib.sha256(b"local sponsorship").hexdigest(),
            question="Do you sponsor local events?",
            occurrences=2,
        )
        second = SupportBotUnknownQuestion(
            question_hash=hashlib.sha256(b"community events").hexdigest(),
            question="Do you support community events?",
            occurrences=3,
        )
        db.session.add_all([first, second])
        db.session.commit()
        first_id, second_id = first.id, second.id

    admin = support_app.test_client()
    _sign_in(admin, "1")
    knowledge_page = admin.get("/admin/support/knowledge")
    assert knowledge_page.status_code == 200
    assert b'class="support-knowledge-question-card"' in knowledge_page.data
    assert b"Do you sponsor local events?" in knowledge_page.data
    assert b"<dt>OCCURRENCES</dt><dd>2</dd>" in knowledge_page.data
    assert b"Mark as reviewed" in knowledge_page.data
    assert b"Convert to FAQ draft" in knowledge_page.data
    assert b"Merge duplicate" in knowledge_page.data

    converted = admin.post(
        f"/admin/support/knowledge/unknown/{first_id}/convert",
        data={
            "topic": "general",
            "title": "Community sponsorship",
            "answer": "Contact customer care to discuss sponsorship requests.",
            "action_type": "connect_to_agent",
        },
    )
    assert converted.status_code == 302
    merged = admin.post(
        f"/admin/support/knowledge/unknown/{second_id}/merge",
        data={"target_id": first_id, "admin_notes": "Same subject"},
    )
    assert merged.status_code == 302

    with support_app.app_context():
        target = db.session.get(SupportBotUnknownQuestion, first_id)
        source = db.session.get(SupportBotUnknownQuestion, second_id)
        faq = db.session.get(SupportBotFAQ, target.linked_faq_id)
        assert target.occurrences == 5
        assert source.merged_into_id == target.id
        assert source.status == "reviewed"
        assert target.status == "reviewed"
        assert faq.status == "draft"
        assert faq.active is False
        assert faq.action_type == "connect_to_agent"


def test_support_bot_playground_previews_approved_knowledge(support_app):
    from app.models import SupportBotFAQ
    from app.services.support_bot_engine import invalidate_knowledge_cache

    with support_app.app_context():
        db.session.add(
            SupportBotFAQ(
                title="Contact support",
                topic="general",
                question="How can I contact support?",
                variations="How do I reach customer care?",
                answer="Use the contact page to reach customer care.",
                status="active",
                active=True,
            )
        )
        db.session.commit()
        invalidate_knowledge_cache()

    admin = support_app.test_client()
    _sign_in(admin, "1")
    response = admin.post(
        "/admin/support/knowledge/playground",
        json={"topic": "general", "question": "How do I reach customer care?"},
    )
    assert response.status_code == 200
    assert "Use the contact page to reach customer care." in response.json["answer"]
    assert response.json["matches"][0]["question"] == "How can I contact support?"


def test_support_bot_rejects_unapproved_generated_text(support_app, monkeypatch):
    from app.models import SupportBotConfiguration
    from app.services import support_bot_engine

    class FakeResponseProvider:
        def generate(self, question, knowledge):
            return "Your refund will arrive tomorrow."

    with support_app.app_context():
        db.session.add(SupportBotConfiguration(id=1, generation_enabled=True))
        db.session.commit()
        monkeypatch.setattr(
            support_bot_engine,
            "get_response_provider",
            lambda: FakeResponseProvider(),
        )
        retrieval = support_bot_engine.KnowledgeRetrieval(
            matches=(
                support_bot_engine.KnowledgeMatch(
                    faq_id=1,
                    title="Refund policy",
                    topic="returns",
                    question="How long does a refund take?",
                    answer="Customer care will confirm the refund timeline.",
                    language="en",
                    priority=0,
                    score=1.0,
                    match_method="exact",
                ),
            ),
            conflicts=(),
            threshold=0.58,
        )
        assert support_bot_engine.compose_knowledge_answer(
            "How long does a refund take?",
            retrieval,
        ) == "Customer care will confirm the refund timeline."


def test_support_bot_feedback_creates_redacted_training_draft(support_app):
    from app.models import (
        SupportBotFAQ,
        SupportBotInteraction,
        SupportBotMessageFeedback,
    )

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(
        customer,
        topic="general",
        body=(
            "Do you sponsor community events? "
            "email me at private@example.test and call 0712345678"
        ),
    )
    assert started.status_code == 201

    with support_app.app_context():
        interaction = SupportBotInteraction.query.one()
        interaction_id = interaction.id
        bot_message_id = interaction.bot_message_id

    admin = support_app.test_client()
    _sign_in(admin, "1")
    reviewed = admin.post(
        f"/admin/support/knowledge/feedback/{bot_message_id}",
        data={"label": "potential_training", "notes": "Check store policy"},
    )
    assert reviewed.status_code == 302
    trained = admin.post(
        f"/admin/support/knowledge/interaction/{interaction_id}/train",
        data={"action_type": "verify_order"},
    )
    assert trained.status_code == 302

    with support_app.app_context():
        feedback = SupportBotMessageFeedback.query.one()
        faq = SupportBotFAQ.query.one()
        assert feedback.label == "potential_training"
        assert faq.status == "draft"
        assert faq.active is False
        assert faq.action_type == "verify_order"
        assert "private@example.test" not in faq.question
        assert "0712345678" not in faq.question


def test_support_bot_settings_are_validated_and_persisted(support_app):
    from app.models import SupportBotConfiguration

    admin = support_app.test_client()
    _sign_in(admin, "1")
    saved = admin.post(
        "/admin/support/knowledge/settings",
        data={
            "confidence_threshold": "0.72",
            "max_results": "7",
            "generation_enabled": "1",
        },
    )
    assert saved.status_code == 302
    invalid = admin.post(
        "/admin/support/knowledge/settings",
        data={"confidence_threshold": "1.5", "max_results": "0"},
    )
    assert invalid.status_code == 302
    with support_app.app_context():
        configuration = db.session.get(SupportBotConfiguration, 1)
        assert configuration.confidence_threshold == 0.72
        assert configuration.max_results == 7
        assert configuration.generation_enabled is True


def test_support_bot_intelligence_migration_is_backup_gated_and_additive(support_app):
    from sqlalchemy import inspect, text

    with support_app.app_context():
        db.drop_all()
        with db.engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE admin_user (id INTEGER PRIMARY KEY)")
            connection.exec_driver_sql(
                "CREATE TABLE support_conversation (id INTEGER PRIMARY KEY)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE support_message (id INTEGER PRIMARY KEY)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE support_bot_faq ("
                "id INTEGER PRIMARY KEY, question VARCHAR(240) NOT NULL, "
                "variations TEXT NOT NULL DEFAULT 'Legacy alternative question', "
                "answer TEXT NOT NULL DEFAULT 'Legacy approved answer', "
                "action_type VARCHAR(32) NOT NULL DEFAULT 'show_products', "
                "active BOOLEAN NOT NULL DEFAULT 1)"
            )
            connection.exec_driver_sql(
                "INSERT INTO support_bot_faq (id, question, active) "
                "VALUES (1, 'Legacy FAQ', 1)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE support_bot_unknown_question ("
                "id INTEGER PRIMARY KEY, question_hash VARCHAR(64) NOT NULL UNIQUE, "
                "question VARCHAR(1000) NOT NULL, occurrences INTEGER NOT NULL DEFAULT 1, "
                "status VARCHAR(16) NOT NULL DEFAULT 'new', "
                "first_seen_at TIMESTAMP NOT NULL, last_seen_at TIMESTAMP NOT NULL, "
                "last_conversation_id INTEGER, reviewed_at TIMESTAMP, "
                "reviewed_by_admin_id INTEGER)"
            )

    runner = support_app.test_cli_runner()
    refused = runner.invoke(
        args=["migrate-support-bot-intelligence-schema"],
    )
    assert refused.exit_code != 0
    with support_app.app_context():
        assert not inspect(db.engine).has_table("support_bot_configuration")

    applied = runner.invoke(
        args=[
            "migrate-support-bot-intelligence-schema",
            "--confirmation",
            "APPLY SUPPORT BOT INTELLIGENCE MIGRATION",
            "--backup-confirmation",
            "I HAVE A VERIFIED RESTORABLE BACKUP",
        ],
    )
    assert applied.exit_code == 0, applied.output
    with support_app.app_context():
        inspector = inspect(db.engine)
        assert inspector.has_table("support_bot_configuration")
        faq_columns = {column["name"] for column in inspector.get_columns("support_bot_faq")}
        assert {
            "title", "action_type", "language", "priority", "status", "review_date",
            "description", "created_by_admin_id", "approved_by_admin_id", "approved_at",
        } <= faq_columns
        assert inspector.has_table("support_bot_faq_variation")
        assert inspector.has_table("support_bot_knowledge_audit")
        interaction_columns = {
            column["name"]
            for column in inspector.get_columns("support_bot_interaction")
        }
        assert {"resolved_faq_id", "resolution_details"} <= interaction_columns
        migrated_faq = db.session.execute(
            text(
                "SELECT question, title, status, action_type, answer "
                "FROM support_bot_faq WHERE id = 1"
            )
        ).one()
        assert tuple(migrated_faq) == (
            "Legacy FAQ",
            "Legacy FAQ",
            "active",
            "show_products",
            "Legacy approved answer",
        )
        variations = db.session.execute(
            text(
                "SELECT question, normalized_question, status, is_primary "
                "FROM support_bot_faq_variation WHERE faq_id = 1"
            )
        ).all()
        assert [tuple(row) for row in variations] == [
            ("Legacy FAQ", "legacy faq", "active", 1),
            ("Legacy alternative question", "legacy alternative question", "active", 0),
        ]

    rerun = runner.invoke(
        args=[
            "migrate-support-bot-intelligence-schema",
            "--confirmation",
            "APPLY SUPPORT BOT INTELLIGENCE MIGRATION",
            "--backup-confirmation",
            "I HAVE A VERIFIED RESTORABLE BACKUP",
        ],
    )
    assert rerun.exit_code == 0, rerun.output
    with support_app.app_context():
        assert db.session.execute(
            text("SELECT COUNT(*) FROM support_bot_faq_variation WHERE faq_id = 1")
        ).scalar_one() == 2


def test_support_chat_degrades_gracefully_before_intelligence_migration(support_app):
    from app.models import (
        SupportBotConfiguration,
        SupportBotFAQEmbedding,
        SupportBotInteraction,
        SupportBotKnowledgeRelationship,
        SupportBotMessageFeedback,
    )

    with support_app.app_context():
        for model in (
            SupportBotMessageFeedback,
            SupportBotInteraction,
            SupportBotKnowledgeRelationship,
            SupportBotFAQEmbedding,
            SupportBotConfiguration,
        ):
            model.__table__.drop(bind=db.engine, checkfirst=True)

    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)
    started = _start_chat(
        customer,
        topic="general",
        body="Do you sponsor community events?",
    )
    assert started.status_code == 201
    assert "didn’t quite understand" in started.json["bot_message"]["body"]

    admin = support_app.test_client()
    _sign_in(admin, "1")
    assert admin.get("/admin/support/knowledge").status_code == 503


def test_support_bot_logs_unknown_questions_with_pii_redacted_and_reviewable(support_app):
    from app.models import SupportBotUnknownQuestion

    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    started = _start_chat(
        client,
        topic="general",
        body="Do you sponsor community events? email me at secret@example.test and call 0712345678",
    )
    assert started.status_code == 201
    assert "won’t guess" in started.json["bot_message"]["body"]

    with support_app.app_context():
        unknown = SupportBotUnknownQuestion.query.one()
        unknown_id = unknown.id
        assert "[email]" in unknown.question
        assert "[phone]" in unknown.question
        assert "secret@example.test" not in unknown.question
        assert "0712345678" not in unknown.question

    admin = support_app.test_client()
    _sign_in(admin, "1")
    reviewed = admin.post(
        f"/admin/support/knowledge/unknown/{unknown_id}",
        data={"status": "reviewed"},
    )
    assert reviewed.status_code == 302
    with support_app.app_context():
        unknown = db.session.get(SupportBotUnknownQuestion, unknown_id)
        assert unknown.status == "reviewed"
        assert unknown.reviewed_by_admin_id is not None


def test_support_bot_resolves_product_followups_and_clears_context(support_app):
    from app.models import Category, Product, SupportBotUnknownQuestion

    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    with support_app.app_context():
        category = Category(name="Socks", slug="socks")
        db.session.add(category)
        db.session.flush()
        db.session.add_all(
            [
                Product(
                    name="Ankle Socks",
                    slug="ankle-socks",
                    category_id=category.id,
                    price_cents=4000,
                    stock_quantity=10,
                ),
                Product(
                    name="Crew Socks",
                    slug="crew-socks",
                    category_id=category.id,
                    price_cents=6000,
                    stock_quantity=4,
                ),
            ]
        )
        db.session.commit()

    initial_product_reply = _start_chat(
        client,
        topic="products",
        body="Show me Ankle Socks",
    )
    assert initial_product_reply.status_code == 201
    assert initial_product_reply.json["bot_message"]["product_cards"][0]["name"] == "Ankle Socks"

    started = _start_chat(
        client,
        topic="general",
        body="I want to buy something",
    )
    assert started.status_code == 201
    assert "what kind of product" in started.json["bot_message"]["body"].lower()
    conversation_id = started.json["conversation"]["id"]

    socks = _reply_to_chat(client, conversation_id, "Socks")
    assert socks.status_code == 201
    assert "Ankle Socks" in socks.json["bot_message"]["body"]
    assert "Crew Socks" in socks.json["bot_message"]["body"]

    both = _reply_to_chat(client, conversation_id, "Both")
    assert both.status_code == 201
    assert "Ankle Socks" in both.json["bot_message"]["body"]
    assert "Crew Socks" in both.json["bot_message"]["body"]

    selected = _reply_to_chat(client, conversation_id, "The first one")
    assert selected.status_code == 201
    assert "Ankle Socks" in selected.json["bot_message"]["body"]
    assert "Crew Socks" not in selected.json["bot_message"]["body"]

    price = _reply_to_chat(client, conversation_id, "How much is that?")
    assert price.status_code == 201
    assert "KSh 40" in price.json["bot_message"]["body"]
    assert "Ankle Socks" in price.json["bot_message"]["body"]

    same = _reply_to_chat(client, conversation_id, "Same")
    assert same.status_code == 201
    assert "same product or the same quantity" in same.json["bot_message"]["body"]

    quantity = _reply_to_chat(client, conversation_id, "How many can I buy?")
    assert quantity.status_code == 201
    assert "10 units available" in quantity.json["bot_message"]["body"]
    assert "ankle-socks" in quantity.json["bot_message"]["body"]

    pictures = _reply_to_chat(client, conversation_id, "Show me")
    assert pictures.status_code == 201
    assert "Ankle Socks" in pictures.json["bot_message"]["body"]
    assert "ankle-socks" in pictures.json["bot_message"]["body"]
    product_cards = pictures.json["bot_message"]["product_cards"]
    assert [card["name"] for card in product_cards] == ["Ankle Socks"]
    assert product_cards[0]["url"].endswith("/ankle-socks")
    assert product_cards[0]["image_url"].endswith("/static/images/mainLogo-160.png")

    history = client.get(
        f"/support/conversations/{conversation_id}/messages?after=0"
    )
    historic_picture_reply = next(
        item
        for item in history.json["messages"]
        if item["body"] == pictures.json["bot_message"]["body"]
    )
    assert historic_picture_reply["product_cards"] == product_cards

    alternative = _reply_to_chat(client, conversation_id, "Another product")
    assert alternative.status_code == 201
    assert "Crew Socks" in alternative.json["bot_message"]["body"]

    that_one = _reply_to_chat(client, conversation_id, "That one")
    assert that_one.status_code == 201
    assert "Crew Socks" in that_one.json["bot_message"]["body"]
    assert "KSh 60" in that_one.json["bot_message"]["body"]

    clarification = _reply_to_chat(client, conversation_id, "I don’t understand")
    assert clarification.status_code == 201
    assert "Crew Socks" in clarification.json["bot_message"]["body"]
    assert "KSh 60" in clarification.json["bot_message"]["body"]

    reset = _reply_to_chat(client, conversation_id, "Forget that product")
    assert reset.status_code == 201
    assert "start fresh" in reset.json["bot_message"]["body"].lower()

    after_reset = _reply_to_chat(client, conversation_id, "How much is that?")
    assert after_reset.status_code == 201
    assert "Tell me the product name" in after_reset.json["bot_message"]["body"]
    assert "Ankle Socks" not in after_reset.json["bot_message"]["body"]
    with support_app.app_context():
        assert SupportBotUnknownQuestion.query.count() == 0


def test_support_contact_reply_includes_tap_to_call_action(support_app):
    client = support_app.test_client()
    _sign_in_customer(client, support_app)

    response = _start_chat(
        client,
        topic="general",
        body="How do I contact Fity Stores support?",
    )

    assert response.status_code == 201
    assert response.json["bot_message"]["support_call_url"] == "tel:+254791305329"


def test_support_bot_fallback_progression_is_idempotent_and_contextual(support_app):
    from app.models import SupportBotUnknownQuestion

    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    first_id = str(uuid4())
    started = _start_chat(
        client,
        topic="general",
        body="Do you sponsor community events?",
        client_message_id=first_id,
    )
    assert started.status_code == 201
    assert "didn’t quite understand" in started.json["bot_message"]["body"]
    assert started.json["quick_replies"] == [
        {"label": "Connect me to customer care", "action": "escalate"}
    ]
    conversation_id = started.json["conversation"]["id"]

    retry = _reply_to_chat(
        client,
        conversation_id,
        "Do you sponsor community events?",
        client_message_id=first_id,
    )
    assert retry.status_code == 200
    assert retry.json["bot_message"]["body"] == started.json["bot_message"]["body"]
    with support_app.app_context():
        assert SupportBotUnknownQuestion.query.one().occurrences == 1

    second = _reply_to_chat(client, conversation_id, "What is the weather on Jupiter?")
    assert "still not sure" in second.json["bot_message"]["body"]
    assert second.json["quick_replies"] == [
        {"label": "Connect me to customer care", "action": "escalate"}
    ]

    understood = _reply_to_chat(client, conversation_id, "How do I reset my password?")
    assert "reset your password" in understood.json["bot_message"]["body"]

    restarted = _reply_to_chat(client, conversation_id, "Do you sponsor community events?")
    assert "didn’t quite understand" in restarted.json["bot_message"]["body"]

    third = _reply_to_chat(client, conversation_id, "Is the moon made of cheese?")
    assert "still not sure" in third.json["bot_message"]["body"]
    fourth = _reply_to_chat(client, conversation_id, "Can you explain quantum farming?")
    assert "having trouble understanding" in fourth.json["bot_message"]["body"]
    fifth = _reply_to_chat(client, conversation_id, "Do you sell rocket fuel?")
    assert "different wording" in fifth.json["bot_message"]["body"]
    assert fifth.json["bot_message"]["body"] != fourth.json["bot_message"]["body"]


def test_support_bot_affirmative_handover_and_farewell_lifecycle(support_app):
    from app.models import Order, SupportConversation

    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    started = _start_chat(
        client,
        topic="general",
        body="Can you help me choose?",
    )
    conversation_id = started.json["conversation"]["id"]

    affirmative = _reply_to_chat(client, conversation_id, "Yes")
    assert affirmative.status_code == 201
    assert "won’t place an order" in affirmative.json["bot_message"]["body"]
    assert affirmative.json["connect_to_agent"] is False
    with support_app.app_context():
        assert Order.query.count() == 0

    corrected = _reply_to_chat(client, conversation_id, "That is not what I asked")
    assert corrected.status_code == 201
    assert "Thanks for clarifying" in corrected.json["bot_message"]["body"]

    manager = _reply_to_chat(client, conversation_id, "I want to speak to a manager")
    assert manager.status_code == 201
    assert manager.json["connect_to_agent"] is True
    assert "connect you with customer care" in manager.json["bot_message"]["body"].lower()

    farewell_client = support_app.test_client()
    _sign_in_customer(farewell_client, support_app, email="farewell@example.test")
    farewell_start = _start_chat(
        farewell_client,
        topic="general",
        body="Hello",
    )
    farewell_id = farewell_start.json["conversation"]["id"]
    farewell_message_id = str(uuid4())
    farewell = _reply_to_chat(
        farewell_client,
        farewell_id,
        "Thanks, bye",
        client_message_id=farewell_message_id,
    )
    assert farewell.status_code == 201
    assert "goodbye" in farewell.json["bot_message"]["body"].lower()
    assert farewell.json["conversation"]["status"] == "closed"
    farewell_retry = _reply_to_chat(
        farewell_client,
        farewell_id,
        "Thanks, bye",
        client_message_id=farewell_message_id,
    )
    assert farewell_retry.status_code == 200
    assert farewell_retry.json["conversation"]["status"] == "closed"
    with support_app.app_context():
        conversation = SupportConversation.query.filter_by(public_id=farewell_id).one()
        assert conversation.status == "closed"


def test_support_bot_unknown_fallback_can_be_accepted_for_handover(support_app):
    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    started = _start_chat(
        client,
        topic="general",
        body="Do you sponsor events?",
    )
    conversation_id = started.json["conversation"]["id"]
    _reply_to_chat(client, conversation_id, "Can you explain quantum farming?")
    third = _reply_to_chat(client, conversation_id, "What is the weather on Mars?")
    assert "Would you like me to connect you with customer care" in (
        third.json["bot_message"]["body"]
    )
    assert any(
        reply["action"] == "escalate"
        for reply in third.json["quick_replies"]
    )

    yes_id = str(uuid4())
    accepted = _reply_to_chat(
        client,
        conversation_id,
        "Yes",
        client_message_id=yes_id,
    )
    assert accepted.status_code == 201
    assert accepted.json["connect_to_agent"] is True

    escalated = client.post(
        f"/support/conversations/{conversation_id}/escalate",
        json={"prior_customer_message_id": yes_id},
    )
    assert escalated.status_code == 200
    assert escalated.json["conversation"]["escalation_requested"] is True


def test_support_bot_fallback_handover_quick_reply_is_accepted(support_app):
    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    started = _start_chat(
        client,
        topic="general",
        body="Do you sponsor community events?",
    )
    conversation_id = started.json["conversation"]["id"]
    _reply_to_chat(client, conversation_id, "What is the weather on Jupiter?")
    third_message_id = str(uuid4())
    third = _reply_to_chat(
        client,
        conversation_id,
        "Can you explain quantum farming?",
        client_message_id=third_message_id,
    )
    assert any(reply["action"] == "escalate" for reply in third.json["quick_replies"])

    escalated = client.post(
        f"/support/conversations/{conversation_id}/escalate",
        json={"prior_customer_message_id": third_message_id},
    )
    assert escalated.status_code == 200
    assert escalated.json["conversation"]["escalation_requested"] is True


@pytest.mark.parametrize(
    "phrase",
    (
        "Connect me to an agent",
        "I need a human",
        "Connect me with a person",
    ),
)
def test_typed_handover_phrases_start_customer_care_search(support_app, phrase):
    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    started = _start_chat(client, topic="general", body="Hello")
    conversation_id = started.json["conversation"]["id"]
    message_id = str(uuid4())

    handover = _reply_to_chat(
        client,
        conversation_id,
        phrase,
        client_message_id=message_id,
    )

    assert handover.status_code == 201
    assert handover.json["connect_to_agent"] is True
    assert "connect you with customer care" in (
        handover.json["bot_message"]["body"].lower()
    )
    escalated = client.post(
        f"/support/conversations/{conversation_id}/escalate",
        json={"prior_customer_message_id": message_id},
    )
    assert escalated.status_code == 200
    assert escalated.json["conversation"]["escalation_requested"] is True


def test_support_schema_migration_requires_both_confirmations(support_app):
    from sqlalchemy import inspect, text
    from app.models import (
        SupportAgentPresence,
        SupportAttachment,
        SupportBotFAQ,
        SupportBotUnknownQuestion,
        SupportConversation,
        SupportMessage,
    )

    with support_app.app_context():
        SupportBotUnknownQuestion.__table__.drop(bind=db.engine)
        SupportBotFAQ.__table__.drop(bind=db.engine)
        SupportAttachment.__table__.drop(bind=db.engine)
        SupportMessage.__table__.drop(bind=db.engine)
        SupportAgentPresence.__table__.drop(bind=db.engine)
        SupportConversation.__table__.drop(bind=db.engine)
        db.session.execute(text(
            "CREATE TABLE support_conversation ("
            "id INTEGER PRIMARY KEY, public_id VARCHAR(32) NOT NULL UNIQUE, "
            "account_id INTEGER, guest_token_hash VARCHAR(64), topic VARCHAR(24) NOT NULL, "
            "status VARCHAR(20) NOT NULL, assigned_admin_id INTEGER, "
            "notification_status VARCHAR(20) NOT NULL, created_at DATETIME NOT NULL, "
            "updated_at DATETIME NOT NULL, last_message_at DATETIME NOT NULL)"
        ))
        db.session.commit()

    runner = support_app.test_cli_runner()
    rejected = runner.invoke(args=["migrate-support-chat-schema"])
    assert rejected.exit_code != 0
    with support_app.app_context():
        assert inspect(db.engine).has_table("support_conversation")
        assert "customer_first_name" not in {
            column["name"] for column in inspect(db.engine).get_columns("support_conversation")
        }

    applied = runner.invoke(
        args=[
            "migrate-support-chat-schema",
            "--confirmation",
            "APPLY SUPPORT CHAT MIGRATION",
            "--backup-confirmation",
            "I HAVE A VERIFIED RESTORABLE BACKUP",
        ]
    )
    assert applied.exit_code == 0, applied.output
    with support_app.app_context():
        inspector = inspect(db.engine)
        assert inspector.has_table("support_conversation")
        assert inspector.has_table("support_message")
        assert inspector.has_table("support_agent_presence")
        assert inspector.has_table("support_attachment")
        assert inspector.has_table("support_bot_faq")
        assert inspector.has_table("support_bot_unknown_question")
        assert {
            "customer_first_name",
            "customer_last_name",
            "escalation_requested_at",
        } <= {
            column["name"] for column in inspector.get_columns("support_conversation")
        }


def test_support_bot_message_segmentation_does_not_leave_joiner_as_unknown_segment():
    from app.services.support_bot_engine import segment_customer_message

    assert segment_customer_message(
        "Do you sell bonnets, how much are they, and can you deliver to Thika?"
    ) == (
        "Do you sell bonnets,",
        "how much are they,",
        "can you deliver to Thika?",
    )


def test_support_bot_handles_customer_name_introduction_and_assistant_identity(support_app):
    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    started = _start_chat(client, topic="general", body="Hello")
    conversation_id = started.json["conversation"]["id"]

    introduced = _reply_to_chat(
        client,
        conversation_id,
        "My name is Kevin, what is your name?",
    )

    assert introduced.status_code == 201
    answer = introduced.json["bot_message"]["body"]
    assert "Nice to meet you, Kevin!" in answer
    assert "FityStores virtual assistant" in answer
    assert "order confirmation" not in answer.lower()
    assert "order reference" not in answer.lower()


def test_single_intent_knowledge_answer_does_not_join_unrelated_faq_answers(support_app):
    from app.services.support_bot_engine import (
        KnowledgeMatch,
        KnowledgeRetrieval,
        compose_knowledge_answer,
    )

    retrieval = KnowledgeRetrieval(
        matches=(
            KnowledgeMatch(
                faq_id=1,
                title="Voucher redemption",
                topic="general",
                question="How do I redeem a gift voucher?",
                answer="Enter the voucher code at checkout.",
                language="en",
                priority=0,
                score=0.74,
                match_method="token",
            ),
            KnowledgeMatch(
                faq_id=2,
                title="Order tracking",
                topic="orders",
                question="How do I track an existing order?",
                answer="Open your account and check Orders.",
                language="en",
                priority=0,
                score=0.63,
                match_method="token",
            ),
        ),
        conflicts=(),
        threshold=0.58,
    )

    with support_app.app_context():
        answer = compose_knowledge_answer(
            "How do I redeem a gift voucher?",
            retrieval,
        )

    assert answer == "Enter the voucher code at checkout."


def test_support_bot_multi_intent_delivery_question_does_not_create_and_segment(support_app):
    from app.models import Category, Product, ShopSettings, SupportBotInteraction

    client = support_app.test_client()
    _sign_in_customer(client, support_app)
    with support_app.app_context():
        category = Category(name="Hair", slug="hair")
        db.session.add(category)
        db.session.flush()
        db.session.add(
            Product(
                name="Satin Hair Bonnet",
                slug="satin-hair-bonnet",
                category_id=category.id,
                price_cents=12000,
                stock_quantity=208,
            )
        )
        settings = ShopSettings.query.first()
        settings.whatsapp_number = "254791305329"
        settings.delivery_area = (
            "Nearby delivery can be discussed on WhatsApp or by calling [phone] "
            "before payment."
        )
        settings.delivery_fee_cents = 1000
        db.session.commit()

    _seed_active_support_faqs(
        support_app,
        [
            {
                "title": "Nearby delivery coverage",
                "topic": "delivery",
                "question": "Can you deliver to Thika?",
                "answer": "Delivery coverage is confirmed after checking the address.",
            },
            {
                "title": "Delivery arrangements",
                "topic": "delivery",
                "question": "Can you deliver to Thika?",
                "answer": "Please contact the store to discuss delivery arrangements.",
            },
        ],
    )

    started = _start_chat(
        client,
        topic="general",
        body="Do you sell bonnets, how much are they, and can you deliver to Thika?",
    )

    assert started.status_code == 201
    answer = started.json["bot_message"]["body"]
    assert "Satin Hair Bonnet" in answer
    assert "KSh 120" in answer
    assert "Delivery area:" in answer
    assert "0791305329" in answer
    assert "https://wa.me/254791305329" in answer
    assert "I found a couple of possible topics" not in answer
    assert "couldn’t confirm this part yet" not in answer
    assert "[phone]" not in answer.lower()
    with support_app.app_context():
        interaction = SupportBotInteraction.query.one()
        segments = interaction.resolution_details["items"]
        assert all(item["text"].strip().casefold() != "and" for item in segments)
        assert all(not item["unresolved"] for item in segments)


def test_delivery_answer_removes_unconfigured_phone_placeholder(support_app):
    from app.models import ShopSettings
    from app.services.support_bot_knowledge import _delivery_answer

    with support_app.app_context():
        settings = ShopSettings.query.first()
        settings.whatsapp_number = ""
        settings.delivery_area = (
            "Nearby delivery can be discussed on WhatsApp or by calling [phone] "
            "before payment."
        )
        settings.delivery_fee_cents = 1000
        db.session.commit()
        answer, _ = _delivery_answer("Do you deliver to Thika?")

    assert "[phone]" not in answer.lower()
    assert "WhatsApp" in answer


@pytest.mark.parametrize(
    "message",
    [
        "I ordered items and am not happy what wrong",
        "I ordered products and still not delivered whats wrong",
        "I placed an order but it hasn't arrived yet",
    ],
)
def test_order_complaints_are_routed_to_private_order_verification(
    support_app, message
):
    customer = support_app.test_client()
    _sign_in_customer(customer, support_app)

    started = _start_chat(customer, topic="general", body=message)

    assert started.status_code == 201
    answer = started.json["bot_message"]["body"]
    assert "verify the order" in answer.lower()
    assert "Please enter your order reference" in answer
    assert "Product availability" not in answer
    assert "Finding products" not in answer
