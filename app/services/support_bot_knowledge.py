from __future__ import annotations

import hashlib
import logging
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from flask import g, has_request_context, url_for
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from app.extensions import db
from app.models import (
    Product,
    ShopSettings,
    SupportBotUnknownQuestion,
    SupportConversation,
    SupportMessage,
)
from app.services.formatting import money
from app.services.product_images import product_display_image, product_image_url
from app.services.support_chat import (
    personalize_support_greeting,
    support_conversation_customer_name,
    support_order_detail_prompt,
    support_order_detail_step,
)
from app.services.support_bot_engine import (
    KnowledgeRetrieval,
    compose_knowledge_answer,
    detect_intent,
    detect_language,
    normalized_text,
    retrieve_knowledge,
    segment_customer_message,
)

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[^a-z0-9]+")
_PII_EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
_PII_PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d ()-]{6,}\d)(?!\w)")
_PII_ORDER_RE = re.compile(r"\bFITYSTORES-[A-Z0-9-]{4,}\b", re.I)
_PII_TRACKING_RE = re.compile(
    r"\b(?:private\s+tracking\s+code|tracking[_ ](?:token|code))"
    r"\s*(?:is|:|=)?\s*[A-Z0-9._~+/-]{8,}",
    re.I,
)
_PII_SECRET_RE = re.compile(
    r"\b(?:pin|otp|one[- ]time code|verification code)"
    r"\s*(?:is|:|=)\s*[A-Z0-9-]{4,}",
    re.I,
)
_PRODUCT_ALIASES = {
    "socks": ("sock", "socks", "ankle sock", "ankle socks"),
    "bonnets": ("bonnet", "bonnets", "hair bonnet", "hair bonnets"),
    "shower caps": ("shower cap", "shower caps"),
    "panties": ("panty", "panties", "thong", "thongs"),
    "boxers": ("boxer", "boxers"),
    "vests": ("vest", "vests", "undershirt", "undershirts"),
    "hair bands": ("hair band", "hair bands", "hairband", "hairbands"),
    "shoes": ("shoe", "shoes", "sneaker", "sneakers", "trainers"),
}
_PRODUCT_INTENT_TERMS = {
    "available", "availability", "buy", "cheap", "cheaper", "cheapest",
    "colour", "colours", "color", "colors", "cost", "discount", "discounts",
    "expensive",
    "image", "images", "in stock", "new arrival", "new arrivals", "photo",
    "photos", "picture", "pictures", "price", "prices", "product",
    "popular", "products", "recommend", "recommendation", "restock",
    "shop", "size", "sizes", "surprise",
    "stock", "variant", "variants", "black", "white", "red", "blue", "ones",
    "more than one", "what do you have", "how much", "how many", "quantity",
}
_ORDER_CONTEXT_TERMS = (
    "order", "orders", "ordered", "ordering",
)
_ORDER_ISSUE_TERMS = (
    "not delivered", "delivered", "not received", "haven t received",
    "have not received", "not arrived", "hasn t arrived", "has not arrived",
    "still waiting", "not happy", "unhappy", "disappointed", "wrong",
    "problem", "issue", "what wrong", "what went wrong", "missing",
)
_ORDER_STATUS_TERMS = {
    "arrive", "cancel", "cancellation", "change", "confirm", "confirmation",
    "delayed", "delivery status", "order status", "receipt", "received",
    "track", "tracking", "where is",
}
_PAYMENT_STATUS_QUESTION_TERMS = {
    "payment status", "was i charged", "money deducted", "payment confirmed",
    "payment received", "did my payment", "has my payment", "order paid",
    "refund status", "where is my refund", "has my refund", "refund received",
    "transaction status", "already paid", "i paid", "paid my order",
    "payment go through", "mpesa go through", "m pesa go through",
    "payment succeeded", "payment successful", "was payment successful",
    "payment failed", "payment not confirmed", "payment not received",
    "order not confirmed", "unpaid", "partially paid", "payment uncertain",
    "reconciliation required", "payment successful", "did my payment fail",
    "has my payment failed", "payment pending", "pending payment",
    "why is my payment pending", "payment still processing",
    "problem with my payment", "payment problem", "payment issue",
}
_DELIVERY_TERMS = {
    "collect", "collection", "deliver", "delivery", "shipping",
}
_HUMAN_TERMS = (
    "administrator", "customer care", "customer support", "human", "live agent",
    "manager", "owner", "real person", "supervisor", "support team",
    "speak to someone", "talk to someone", "talk to a person", "talk to a human",
    "talk to an agent", "speak to a person", "speak to a human",
    "connect me to an agent", "connect me with an agent",
    "connect me to a human", "connect me with a human",
    "connect me to a person", "connect me with a person",
    "connect me to customer care", "connect me with customer care",
    "i need an agent", "i need a person",
)
_HANDOVER_CANCEL_TERMS = (
    "i don't need a human", "i do not need a human", "i dont need a human",
    "i don't need human", "i do not need human",
    "i don't need an agent", "i do not need an agent",
    "i don't need a person", "i do not need a person",
    "i no longer need a human", "i no longer need an agent",
    "i don't want a human", "i do not want a human",
    "i don't want an agent", "i do not want an agent",
    "stop looking for a human", "stop looking for human",
    "stop looking for an agent", "stop looking for agent",
    "stop searching for a human", "stop searching for human",
    "stop searching for an agent", "stop searching for agent",
    "stop looking for customer care", "stop searching for customer care",
    "do not connect me to a human", "don't connect me to a human",
    "do not connect me to an agent", "don't connect me to an agent",
    "cancel the agent request", "cancel my agent request",
    "cancel the human request", "i changed my mind about an agent",
    "no human needed", "no agent needed",
)
_WAITING_FRUSTRATION_TERMS = (
    "you are taking long", "you re taking long",
    "you are taking too long", "you re taking too long",
    "taking too long", "taking a long time", "you are taking forever",
    "you re taking forever", "this is taking long", "this is taking too long",
    "this is taking forever", "it s taking too long",
    "waiting too long", "i have been waiting", "i ve been waiting",
    "still waiting", "where is the agent", "where is the human",
    "why is it taking", "why are you taking so long",
    "you are slow", "you re slow", "any update", "no one is coming",
    "this is frustrating", "i am getting frustrated", "i m getting frustrated",
)
_HUMAN_REPLY = {"label": "Connect me to customer care", "action": "escalate"}
_TOPIC_REPLIES = (
    {"label": "Products", "message": "I have a product question", "action": "reply"},
    {"label": "Orders", "message": "I need help with an order", "action": "reply"},
    {"label": "Payments", "message": "I have a payment question", "action": "reply"},
    {"label": "Delivery", "message": "I have a delivery question", "action": "reply"},
)
_HELP_MENU_REPLIES = (
    *_TOPIC_REPLIES,
    {"label": "Returns", "message": "I need help with a return or refund", "action": "reply"},
)
_HELP_MENU_MARKER = "pick a topic below or type your question"
_HELP_MENU_ANSWER = (
    "I can help with products and availability, orders, payments, delivery and "
    "collection, returns and refunds, accounts, and general store questions. "
    "Pick a topic below or type your question."
)
_BROAD_HELP_REQUESTS = {
    "help",
    "help me",
    "help please",
    "please help",
    "i need help",
    "i need some help",
    "can you help",
    "can you help me",
    "can someone help me",
    "i need assistance",
    "i need some assistance",
    "how can you help",
    "how can you help me",
    "what can you help with",
    "what can you help me with",
    "what do you help with",
    "what can i ask",
    "what can i ask you",
    "what topics can you help with",
    "i have a question",
    "nahitaji msaada",
    "naomba msaada",
    "nisaidie",
}
_RESOLUTION_REPLIES = (
    {"label": "That answered my question", "action": "resolve"},
    {"label": "Connect me to customer care", "action": "escalate"},
)
_RELATED_PRODUCT_REPLIES = (
    {"label": "Check colours and sizes", "message": "Do you have other colours or sizes?", "action": "reply"},
    {"label": "See pictures", "message": "Can I see more pictures?", "action": "reply"},
)
_ORDER_GUIDANCE_REPLIES = (
    {"label": "Check an existing order", "message": "I need to check my order status", "action": "reply"},
    {"label": "Help me place an order", "message": "How do I place an order?", "action": "reply"},
    _HUMAN_REPLY,
)
_AFFIRMATIVE_RESPONSES = {
    "yes", "yeah", "yep", "yup", "sure", "okay", "ok", "sawa",
}
_NEGATIVE_RESPONSES = {"no", "nope", "nah", "not now", "no thanks"}
_CONTEXT_RESET_PHRASES = (
    "start over", "start again", "start fresh", "start from the beginning",
    "forget everything", "forget that product", "forget about that product",
    "forget about everything", "never mind", "nevermind", "change my mind",
    "change plans", "let us start over", "let s start over", "lets start over",
)
_CORRECTION_PHRASES = (
    "that is not what i asked", "that s not what i asked",
    "no that is not what i meant", "no that s not what i meant",
    "you misunderstood", "you got me wrong", "read my message again",
    "no listen", "i mean", "i meant",
)
_REPEAT_PHRASES = (
    "explain again", "explain that again", "say that differently",
    "say that another way", "repeat that", "repeat what you said",
    "tell me again", "repeat",
    "i do not understand", "i don t understand",
    "i do not get it", "i don t get it", "what do you mean",
    "can you clarify", "please clarify",
)
_FALLBACK_PREFIXES = (
    "Sorry, I didn’t quite understand that.",
    "I’m still not sure what you mean.",
    "I’m having trouble understanding.",
    "I’m still not understanding this question.",
)
_ACTIVE_TRACE: ContextVar[dict[str, Any] | None] = ContextVar(
    "support_bot_active_trace",
    default=None,
)


@dataclass(frozen=True)
class _SupportConversationContext:
    last_assistant: SupportMessage | None
    last_customer: SupportMessage | None
    last_topic: str
    fallback_count: int


def _normalize(value: str) -> str:
    return _TOKEN_RE.sub(" ", (value or "").casefold()).strip()


def _contains_phrase(text: str, phrase: str) -> bool:
    normalized_phrase = _normalize(phrase)
    return bool(normalized_phrase and f" {normalized_phrase} " in f" {text} ")


def _has_any(text: str, phrases) -> bool:
    return any(_contains_phrase(text, phrase) for phrase in phrases)


def _is_broad_help_request(question: str) -> bool:
    normalized = _normalize(question)
    for greeting in ("hello", "hi", "hey", "sasa", "habari"):
        if normalized.startswith(greeting + " "):
            normalized = normalized[len(greeting) + 1:]
            break
    return normalized in _BROAD_HELP_REQUESTS


_GREETING_RESPONSES = {
    _normalize("Hello"): "Hello! Welcome to FityStores. How can I help you today?",
    _normalize("Hi"): "Hi there! Welcome to FityStores. What are you looking for today?",
    _normalize("Hey"): "Hey! Glad to have you here. How can I assist you?",
    _normalize("Good morning"): "Good morning! Welcome to FityStores. How can I help?",
    _normalize("Good afternoon"): "Good afternoon! What can I help you find today?",
    _normalize("Good evening"): "Good evening! Welcome to FityStores.",
    _normalize("Hae"): "Hey! Welcome to FityStores. How can I help you?",
    _normalize("Sasa"): "Sasa! Karibu FityStores. Unatafuta nini leo?",
    _normalize("Habari"): "Habari! Karibu FityStores. How can I assist you?",
    _normalize("Hi there"): "Hello! What can I help you with today?",
    _normalize("Anyone there?"): "Yes! I'm here and ready to help. What do you need?",
    _normalize("Are you online?"): (
        "Yes! You can ask me about products, prices, orders and delivery."
    ),
    _normalize("Can you help me?"): "Of course! Tell me what you need help with.",
    _normalize("I need assistance"): (
        "I'm happy to help. Is it about a product, an order or something else?"
    ),
    _normalize("Hello there"): "Hello! Welcome to FityStores. How can I help you today?",
    _normalize("Hey there"): "Hey! Glad to have you here. How can I assist you?",
    _normalize("Are you there?"): "Yes! I'm here and ready to help. What do you need?",
    _normalize("Anybody there?"): "Yes! I'm here and ready to help. What do you need?",
    _normalize("Niaje"): "Niaje! Karibu FityStores.",
    _normalize("Mambo"): "Poa! Unatafuta nini leo?",
    _normalize("Poa?"): "Safi kabisa! Nikusaidie aje?",
}

_CONVERSATIONAL_RESPONSES = {
    _normalize("Who are you?"): (
        "I'm the FityStores virtual assistant. I can help with products, prices, "
        "orders and customer support."
    ),
    _normalize("What is your name?"): "I'm the FityStores virtual assistant.",
    _normalize("Who am I speaking to?"): (
        "You're chatting with the FityStores virtual assistant."
    ),
    _normalize("Are you a bot?"): (
        "Yes! I'm FityStores' automated assistant. I can help you find information quickly."
    ),
    _normalize("What can you do?"): (
        "I can help you explore products, check prices, find order information "
        "and answer common questions."
    ),
    _normalize("Are you human?"): (
        "I'm an automated assistant, but I'm here to make shopping easier for you!"
    ),
    _normalize("What's your name?"): "I'm the FityStores assistant.",
    _normalize("Do you understand English?"): "Yes! You can communicate with me in English.",
    _normalize("Do you understand Kiswahili?"): (
        "Ndiyo! Unaweza kuzungumza nami kwa Kiswahili."
    ),
    _normalize("Thank you"): "You're very welcome! Happy to help.",
    _normalize("Thank you so much"): "You're very welcome! Happy to help.",
    _normalize("Thanks"): "You're welcome!",
    _normalize("Thanks so much"): "You're welcome!",
    _normalize("Many thanks"): "You're very welcome! Happy to help.",
    _normalize("Asante"): "Karibu sana!",
    _normalize("Thanks a lot"): "It's my pleasure!",
    _normalize("That's helpful"): "Glad I could help!",
    _normalize("Perfect"): "Great! Let me know if you need anything else.",
    _normalize("Nice"): "Glad you like it!",
    _normalize("Awesome"): "Awesome! What else can I help you with?",
    _normalize("Good job"): "Thank you! We appreciate you choosing FityStores.",
    _normalize("Cool"): "Great! I'm here if you need anything else.",
    _normalize("Bye"): "Goodbye! Thanks for visiting FityStores.",
    _normalize("Goodbye"): "Take care, and we hope to serve you again!",
    _normalize("See you"): "See you next time!",
    _normalize("Goodnight"): "Goodnight! Thank you for shopping with FityStores.",
    _normalize("Talk later"): "Sure! I'll be here when you need assistance.",
    _normalize("That's all"): "Alright! Thank you for visiting FityStores.",
    _normalize("I'm done"): "No problem. Have a wonderful day!",
    _normalize("See you soon"): "We look forward to serving you again!",
    _normalize("See you later"): "See you next time!",
    _normalize("Maybe"): "That’s okay. Take your time, and tell me what you need whenever you’re ready.",
    _normalize("Nothing"): "No problem. I’m here if you need help with anything else.",
    _normalize("Let's go back"): "Of course. What would you like to return to—products, an order, payment or delivery?",
    _normalize("Go back"): "Of course. What would you like to return to—products, an order, payment or delivery?",
    _normalize("I don't know how to explain"): (
        "That’s okay. Use any words you can, or tell me whether it’s about a product, "
        "order, payment or delivery. I can connect you with customer care too."
    ),
    _normalize("Talk to you later"): "Sure! I'll be here when you need assistance.",
    _normalize("Thanks, bye"): "You're welcome! Goodbye, and thank you for visiting FityStores.",
    _normalize("Thank you, bye"): "You're very welcome! Goodbye, and we hope to serve you again.",
    _normalize("I want to shop"): (
        "Wonderful! Browse our current products here: {shop_url}. "
        "Tell me what you're looking for and I'll check the latest details."
    ),
    _normalize("I'm looking for something"): "Sure! Tell me what you're looking for.",
    _normalize("I want to buy"): (
        "Great! What kind of product are you looking for? You can also browse the "
        "current catalogue here: {shop_url}."
    ),
    _normalize("I want to buy something"): (
        "Great! What kind of product are you looking for? You can also browse the "
        "current catalogue here: {shop_url}."
    ),
    _normalize("Help me choose"): (
        "Of course! Tell me what type of product, colour, size or budget you have in mind."
    ),
    _normalize("Can you help me choose?"): (
        "Of course! Tell me what type of product, colour, size or budget you have in mind."
    ),
    _normalize("Could you help me choose?"): (
        "Of course! Tell me what type of product, colour, size or budget you have in mind."
    ),
    _normalize("I'm just browsing"): (
        "That's perfectly fine! Take your time exploring our collection."
    ),
    _normalize("I'm not sure"): "No worries! Tell me what you're considering and I'll help.",
    _normalize("Let me think"): "Of course. Take your time.",
    _normalize("I'll come back later"): "You're welcome anytime!",
    _normalize("I'm confused"): "No problem. Tell me which part you'd like me to explain.",
    _normalize("I don't know what to buy"): (
        "Let's start with what type of product you're interested in."
    ),
    _normalize("Maybe later"): "That's okay! We'll be happy to assist whenever you're ready.",
    _normalize("Okay"): "Alright! Is there anything else I can help you with?",
    _normalize("Ok"): "Great! Let me know if you need anything.",
    _normalize("K"): "Alright!",
    _normalize("Yes"): "Great! Please tell me a little more so I can help.",
    _normalize("No"): "No problem! What else can I help you with?",
    _normalize("Sure"): "Perfect!",
    _normalize("Hmm"): "Take your time. What would you like to know?",
    _normalize("Wow"): "Glad you like it!",
    _normalize("Really?"): "Yes! Let me help you check the details.",
    _normalize("Why?"): "I'll gladly explain. Which part are you referring to?",
    _normalize("How?"): "Sure! Let me walk you through it.",
    _normalize("What?"): "What would you like me to clarify?",
    _normalize("Wait"): "No problem. Take your time.",
    _normalize("Help"): "I'm here! What do you need help with?",
    _normalize("Nataka kununua"): "Karibu! Unataka kununua bidhaa gani?",
    _normalize("Asante sana"): "Karibu sana! Tunafurahi kukuhudumia.",
    _normalize("Sawa basi"): "Sawa! Tuko hapa ukihitaji msaada.",
    _normalize("Nitumie picha"): "Sawa! Ni bidhaa gani ungependa kuona picha zake?",
    _normalize("Niko interested"): (
        "Vizuri! Ungependa kujua zaidi kuhusu bidhaa gani?"
    ),
    _normalize("I'm disappointed"): (
        "I'm sorry about that. Please tell me what happened so we can help."
    ),
    _normalize("This is frustrating"): (
        "I understand. Let me help you find a solution."
    ),
    _normalize("I'm angry"): (
        "I’m sorry this has been frustrating. Tell me what happened and I’ll try to "
        "help, or choose customer care if you’d prefer a person."
    ),
    _normalize("You are useless"): (
        "I’m sorry I haven’t helped yet. Tell me what you need, or choose customer "
        "care and a person can assist."
    ),
    _normalize("You people are scammers"): (
        "I’m sorry you’re concerned. Please tell me what happened so customer care "
        "can review it. I won’t guess about a payment or order."
    ),
    _normalize("Stop wasting my time"): (
        "I’m sorry this is taking longer than it should. Tell me what needs fixing, "
        "or choose customer care to speak with a person."
    ),
    _normalize("I have a complaint"): (
        "I'm listening. Please explain the issue so we can assist."
    ),
    _normalize("You made a mistake"): (
        "I'm sorry. Let me help you report and resolve the issue."
    ),
    _normalize("This is bad service"): (
        "We're sorry to hear that. Your feedback matters to us."
    ),
    _normalize("Why is the website slow?"): (
        "Sorry for the inconvenience. I can't diagnose live performance from chat. "
        "Try reloading the page and checking your connection; if it continues, "
        "please contact customer care."
    ),
    _normalize("How do I use this website?"): (
        "Browse products here: {shop_url}. Open a product to check its current details, "
        "add it to your cart, then sign in with a verified email to complete checkout: "
        "{checkout_url}."
    ),
    _normalize("Why can't I add products to my cart?"): (
        "Check the product page for current availability and select any required "
        "size or colour. If it still won't add, share the product link with customer care."
    ),
    _normalize("Why is my cart empty?"): (
        "I can't see your browser cart from chat. Check that you're signed into the "
        "same account and reload the page. If it is still empty, customer care can help."
    ),
    _normalize("Why can't I log in?"): (
        "Use the FityStores sign-in page to request a fresh email code: {login_url}. "
        "If you still can't sign in, contact customer care."
    ),
    _normalize("Why am I not receiving my verification code?"): (
        "Check that the email address is correct and look in your spam folder. "
        "Then request a fresh code from the sign-in page: {login_url}. "
        "Never share the code with anyone."
    ),
    _normalize("Why is checkout not working?"): (
        "Checkout requires a signed-in account with a verified email. Sign in first, "
        "then try checkout again: {checkout_url}. If the problem continues, contact customer care."
    ),
    _normalize("Why can't I upload my profile picture?"): (
        "I don't have a confirmed profile-picture upload process recorded. Please "
        "contact customer care so they can check the available account options."
    ),
    _normalize("How do I update my account?"): (
        "Sign in and review the available account settings here: {account_url}. "
        "If the detail you need to change isn't listed, contact customer care."
    ),
    _normalize("Is my information safe?"): (
        "Our Privacy Policy explains how website information is handled: {privacy_url}. "
        "Never share your password, email verification code or M-Pesa PIN in chat."
    ),
    _normalize("Is this your official website?"): (
        "FityStores is the shop name used on this website. The About and Contact pages "
        "show the operator and current contact details: {about_url} and {contact_url}."
    ),
    _normalize("Can I shop using my phone?"): (
        "Yes! You can browse and shop through this website on your phone's browser."
    ),
    _normalize("Do you have an app?"): (
        "I don't have an official FityStores app listing recorded. You can shop using "
        "this website in your phone's browser."
    ),
    _normalize("How do I report a problem?"): (
        "Please describe what happened here, or contact the store using the current "
        "details on the Contact page: {contact_url}."
    ),
}

_CONVERSATIONAL_RESPONSES.update(
    {
        _normalize("I am not sure"): _CONVERSATIONAL_RESPONSES[
            _normalize("I'm not sure")
        ],
        _normalize("I'm frustrated"): _CONVERSATIONAL_RESPONSES[
            _normalize("This is frustrating")
        ],
        _normalize("This website isn't working"): (
            "Sorry for the inconvenience. I can't diagnose the problem from chat. "
            "Please reload the page and contact customer care if it continues."
        ),
        _normalize("This website is not working"): (
            "Sorry for the inconvenience. I can't diagnose the problem from chat. "
            "Please reload the page and contact customer care if it continues."
        ),
        _normalize("Why is the site slow?"): _CONVERSATIONAL_RESPONSES[
            _normalize("Why is the website slow?")
        ],
        _normalize("Why can't I sign in?"): _CONVERSATIONAL_RESPONSES[
            _normalize("Why can't I log in?")
        ],
        _normalize("Checkout is not working"): _CONVERSATIONAL_RESPONSES[
            _normalize("Why is checkout not working?")
        ],
        _normalize("Why can't I add this to my cart?"): (
            _CONVERSATIONAL_RESPONSES[
                _normalize("Why can't I add products to my cart?")
            ]
        ),
        _normalize("I didn't receive my verification code"): (
            _CONVERSATIONAL_RESPONSES[
                _normalize("Why am I not receiving my verification code?")
            ]
        ),
        _normalize("Is my data safe?"): _CONVERSATIONAL_RESPONSES[
            _normalize("Is my information safe?")
        ],
        _normalize("Do you have a mobile app?"): _CONVERSATIONAL_RESPONSES[
            _normalize("Do you have an app?")
        ],
    }
)

_AUTO_HANDOVER_TERMS = (
    "nobody is helping", "nobody helping", "no one is helping", "no one helping",
)


def _is_bot_message(message: SupportMessage) -> bool:
    return (
        message.sender_type == "agent"
        and message.sender_admin_id is None
        and message.sender_name == "FityStores Assistant"
    )


def _is_context_reset(question: str) -> bool:
    return _has_any(_normalize(question), _CONTEXT_RESET_PHRASES)


def _is_fallback_reply(message: SupportMessage) -> bool:
    body = message.body.casefold()
    return any(prefix.casefold() in body for prefix in _FALLBACK_PREFIXES)


def _conversation_context(
    conversation: SupportConversation | None,
    current_message_id: int | None,
) -> _SupportConversationContext:
    if not conversation:
        return _SupportConversationContext(None, None, "general", 0)
    history = SupportMessage.query.filter_by(
        conversation_id=conversation.id
    ).order_by(SupportMessage.id.desc())
    if current_message_id is not None:
        history = history.filter(SupportMessage.id < current_message_id)
    messages = history.limit(24).all()
    last_assistant = next((message for message in messages if _is_bot_message(message)), None)
    last_customer = next(
        (message for message in messages if message.sender_type == "customer"),
        None,
    )
    short_messages = _AFFIRMATIVE_RESPONSES | _NEGATIVE_RESPONSES | {
        "hmm", "okay", "ok", "k", "yes", "no", "sure", "maybe",
    }
    last_topic = conversation.topic
    for message in messages:
        if message.sender_type != "customer":
            continue
        normalized = _normalize(message.body)
        if _is_context_reset(normalized):
            last_topic = "general"
            break
        if (
            normalized in short_messages
            or normalized in _GREETING_RESPONSES
            or _has_any(normalized, _REPEAT_PHRASES)
            or _has_any(normalized, _CORRECTION_PHRASES)
        ):
            continue
        last_topic = _topic_for_question(conversation.topic, normalized)
        break

    fallback_count = 0
    expecting_assistant = True
    for message in messages:
        if expecting_assistant:
            if not _is_bot_message(message) or not _is_fallback_reply(message):
                break
            fallback_count += 1
            expecting_assistant = False
        elif message.sender_type == "customer":
            if _is_context_reset(message.body):
                break
            expecting_assistant = True
        else:
            break
    return _SupportConversationContext(
        last_assistant,
        last_customer,
        last_topic,
        fallback_count,
    )


def _assistant_offered_handover(context: _SupportConversationContext) -> bool:
    return bool(
        context.last_assistant
        and _has_any(
            _normalize(context.last_assistant.body),
            (
                "connect you with customer care",
                "connect you to customer care",
                "would you like to connect",
                "choose customer care",
                "connect me to customer care",
            ),
        )
    )


def support_human_handover_requested(
    question: str,
    *,
    conversation: SupportConversation | None = None,
    current_message_id: int | None = None,
) -> bool:
    normalized = _normalize(question)
    if support_human_handover_cancel_requested(question):
        return False
    if _has_any(normalized, _HUMAN_TERMS) or _has_any(
        normalized, _AUTO_HANDOVER_TERMS
    ):
        return True
    if normalized not in _AFFIRMATIVE_RESPONSES:
        return False
    context = _conversation_context(conversation, current_message_id)
    return _assistant_offered_handover(context)


def support_human_handover_cancel_requested(question: str) -> bool:
    normalized = _normalize(question)
    if _has_any(normalized, _HANDOVER_CANCEL_TERMS):
        return True

    # Interpret natural-language refusals and reversals, not just a fixed
    # collection of exact sentences. Keep this scoped to human handover so
    # ordinary negative answers do not cancel unrelated workflows.
    refusal_of_handover = re.search(
        r"\b(?:i do not|i don t|don t|i dont|do not|dont|no longer|not anymore|never)\b"
        r".{0,55}\b(?:want|need|speak|talk|connect|connecting|connected|"
        r"connection|send|call|calling|human|agent|person|someone|anyone|"
        r"customer care|support|handover|queue)\b",
        normalized,
    )
    stop_handover = re.search(
        r"\b(?:stop|cancel|withdraw|end)\b.{0,55}\b"
        r"(?:connect|connecting|connected|connection|search|looking|finding|"
        r"send|calling|call|agent|human|person|someone|anyone|customer care|"
        r"support|handover|queue)\b",
        normalized,
    )
    prefer_self_service = re.search(
        r"\b(?:continue|carry on|handle it|do it)\b.{0,30}\b"
        r"(?:myself|on my own|with you|here)\b",
        normalized,
    )
    changed_mind = re.search(
        r"\b(?:changed my mind|never mind|nevermind)\b.{0,45}\b"
        r"(?:myself|on my own|with you|here|instead)\b",
        normalized,
    )
    return bool(
        refusal_of_handover
        or stop_handover
        or prefer_self_service
        or changed_mind
    )


def support_waiting_frustration_requested(question: str) -> bool:
    return _has_any(_normalize(question), _WAITING_FRUSTRATION_TERMS)


def support_bot_should_close_conversation(question: str) -> bool:
    normalized = _normalize(question)
    return normalized in {
        "bye", "goodbye", "good night", "goodnight", "see you",
        "see you later", "see you soon", "talk later", "talk to you later",
        "that is all", "that s all", "i am done", "i m done",
        "i ll come back later", "i will come back later",
        "thanks bye", "thank you bye",
    }


def support_bot_context_reset_requested(question: str) -> bool:
    return _is_context_reset(question)


def support_bot_handover_offered(answer: str) -> bool:
    return _has_any(
        _normalize(answer),
        (
            "connect you with customer care",
            "connect you to customer care",
            "would you like to connect",
            "choose customer care",
            "connect me to customer care",
        ),
    )


def support_bot_retry_quick_replies(
    conversation: SupportConversation,
    answer: str = "",
) -> list[dict]:
    if conversation.status != "waiting" or conversation.escalation_requested_at:
        return []
    if _HELP_MENU_MARKER in answer.casefold():
        return list(_HELP_MENU_REPLIES)
    if support_bot_handover_offered(answer):
        return [_HUMAN_REPLY]
    return []


def _has_previous_assistant_reply(
    conversation: SupportConversation | None,
    current_message_id: int | None,
) -> bool:
    if not conversation:
        return False
    history = SupportMessage.query.filter(
        SupportMessage.conversation_id == conversation.id,
        SupportMessage.sender_type == "agent",
        SupportMessage.sender_admin_id.is_(None),
    )
    if current_message_id is not None:
        history = history.filter(SupportMessage.id < current_message_id)
    return history.first() is not None


def _customer_name_introduction(question: str) -> str | None:
    introduction = re.match(
        r"^\s*(?:my name is|call me)\s+(.+?)\s*$",
        " ".join((question or "").split()),
        re.I,
    )
    if not introduction:
        return None
    name_text = introduction.group(1).strip()
    asks_assistant_name = re.search(
        r"\s*,?\s*(?:and\s+)?(?:what(?:\s+is|['’]s)|who(?:\s+is|['’]s))"
        r"\s+your\s+name\s*[?.!]*$",
        name_text,
        re.I,
    )
    if asks_assistant_name:
        name_text = name_text[:asks_assistant_name.start()]
    name = " ".join(name_text.strip(" ,.!?").split())
    if not re.fullmatch(
        r"[A-Za-z][A-Za-z'’\-]*(?:\s+[A-Za-z][A-Za-z'’\-]*){0,2}",
        name,
    ):
        return None
    if asks_assistant_name:
        return (
            f"Nice to meet you, {name}! I’m the FityStores virtual assistant. "
            "How can I help you today?"
        )
    return f"Nice to meet you, {name}! How can I help you today?"


def _conversational_answer(
    question: str,
    conversation: SupportConversation | None,
    current_message_id: int | None,
):
    normalized = _normalize(question)
    if _is_context_reset(normalized):
        if conversation:
            conversation.topic = "general"
        return (
            "No problem—we’ll start fresh and I won’t rely on the earlier product "
            "or question context. What would you like help with now?",
            list(_TOPIC_REPLIES),
        )

    if normalized in _GREETING_RESPONSES:
        if _has_previous_assistant_reply(conversation, current_message_id):
            products = Product.query.filter_by(active=True).order_by(
                Product.name.asc()
            ).all()
            context_product = _context_product(
                conversation,
                products,
                current_message_id,
                question,
            )
            if context_product:
                return (
                    f"Hi again! We were looking at {context_product.name}. "
                    "Would you like its current price, availability, sizes or colours?",
                    list(_TOPIC_REPLIES) + list(_RELATED_PRODUCT_REPLIES),
                )
            return (
                "Hello again! I'm here to help. What would you like to know?",
                list(_TOPIC_REPLIES),
            )
        return _GREETING_RESPONSES[normalized], list(_TOPIC_REPLIES)

    if _has_any(normalized, ("angry", "scammers", "wasting my time", "useless")):
        return (
            "I’m sorry this has been frustrating. Tell me what happened and I’ll "
            "try to help, or choose customer care if you’d prefer a person.",
            list(_TOPIC_REPLIES),
        )

    answer = _CONVERSATIONAL_RESPONSES.get(normalized)
    if answer:
        return (
            answer.format(
                shop_url=url_for("public.shop"),
                login_url=url_for("customer.login"),
                checkout_url=url_for("public.checkout"),
                account_url=url_for("customer.dashboard"),
                privacy_url=url_for("public.privacy_policy"),
                about_url=url_for("public.about"),
                contact_url=url_for("public.contact"),
            ),
            list(_TOPIC_REPLIES),
        )
    return None


def _topic_for_question(topic: str, text: str) -> str:
    if _has_any(
        text,
        ("payment", "paid", "mpesa", "m pesa", "pay", "transaction", "cash"),
    ):
        return "payments"
    # An order complaint must take priority over generic delivery/product
    # classification. Customers commonly say "ordered", "not delivered",
    # "not happy", or "still waiting" rather than "order status".
    if _has_any(text, _ORDER_CONTEXT_TERMS) and _has_any(text, _ORDER_ISSUE_TERMS):
        return "orders"
    if _has_any(text, _DELIVERY_TERMS):
        return "delivery"
    if _has_any(
        text,
        (
            "return", "refund", "exchange", "wrong product", "damaged",
            "money back", "give me my money",
        ),
    ):
        return "returns"
    if _has_any(
        text,
        (
            "order", "orders", "ordered", "ordering", "tracking", "track",
            "checkout", "cart", "cancel", "cancellation", "change my order",
            "order number", "order status",
            "how to order", "place an order", "buy something", "add to cart",
        ),
    ):
        return "orders"
    if _has_any(text, _PRODUCT_INTENT_TERMS) or _product_aliases_in_text(text):
        return "products"
    return topic if topic in {"general", "orders", "payments", "delivery", "returns", "products"} else "general"


def _product_aliases_in_text(text: str) -> list[str]:
    return [
        category
        for category, aliases in _PRODUCT_ALIASES.items()
        if _has_any(text, aliases)
    ]


def _product_matches_alias(product: Product, aliases: tuple[str, ...]) -> bool:
    name = _normalize(product.name)
    category = _normalize(product.category.name if product.category else "")
    return any(
        _contains_phrase(name, alias) or _contains_phrase(category, alias)
        for alias in aliases
    )


def _product_inventory(product: Product) -> int:
    active_variants = product.active_variants
    if active_variants:
        return sum(
            max(0, (variant.stock_quantity or 0) - (variant.reserved_quantity or 0))
            for variant in active_variants
        )
    return max(0, (product.stock_quantity or 0) - (product.reserved_quantity or 0))


def _product_prices(product: Product) -> list[int]:
    active_variants = product.active_variants
    prices = [
        variant.effective_price_cents
        for variant in active_variants
        if variant.effective_price_cents is not None
    ]
    if prices:
        return prices
    return [product.price_cents] if product.price_cents is not None else []


def _product_price_label(product: Product, currency: str) -> str:
    prices = _product_prices(product)
    if not prices:
        return money(None, currency)
    low, high = min(prices), max(prices)
    if low == high:
        return money(low, currency)
    return f"{money(low, currency)}–{money(high, currency)}"


def _product_is_discounted(product: Product) -> bool:
    return product.has_discount or any(
        variant.has_discount for variant in product.active_variants
    )


def _product_line(product: Product, currency: str, *, include_image: bool = False) -> str:
    quantity = _product_inventory(product)
    availability = f"In stock ({quantity})" if quantity else "Currently unavailable"
    line = (
        f"{product.name} — {_product_price_label(product, currency)} — {availability} — "
        f"{url_for('public.product_detail', slug=product.slug)}"
    )
    if include_image:
        image = product_display_image(product)
        if image:
            image_url = product_image_url(image)
            if image_url:
                line += f" — Picture: {image_url}"
    return line


def _bounded_list(title: str, products: list[Product], currency: str, *, include_image=False) -> str:
    lines = [title]
    for product in products[:5]:
        line = f"• {_product_line(product, currency, include_image=include_image)}"
        candidate = "\n".join((*lines, line))
        if len(candidate) > 1850:
            break
        lines.append(line)
    return "\n".join(lines)


def _product_listing_intro(
    question: str,
    aliases: list[str],
    products: list[Product],
) -> str:
    normalized = _normalize(question)
    labels = {
        "bonnets": "hair bonnets",
        "hair bands": "hair bands",
        "shoes": "shoes",
        "shower caps": "shower caps",
        "socks": "socks",
        "panties": "panties",
        "boxers": "boxers",
        "vests": "vests",
    }
    category_label = " and ".join(labels.get(alias, alias) for alias in aliases)
    is_price_question = _has_any(
        normalized,
        ("how much", "price", "prices", "cost", "costs", "what does it cost"),
    )
    has_stock = any(_product_inventory(product) > 0 for product in products)

    if is_price_question:
        subject = products[0].name if len(products) == 1 else category_label or "these products"
        return f"Here is the current price and stock information for {subject}:"
    if not has_stock and len(products) == 1:
        return (
            f"We do list {products[0].name}, but it is currently out of stock. "
            "Here is its current listing:"
        )
    if not has_stock:
        subject = category_label or "these products"
        return (
            f"We do list {subject}, but none are currently in stock. "
            "Here are the current listings:"
        )
    if len(products) == 1:
        return (
            f"Yes, we do! {products[0].name} is currently in stock. "
            "Here are the details:"
        )
    if category_label:
        return (
            f"Yes, we do! Here are our current options for {category_label}; "
            "stock is shown for each:"
        )
    return "Here are the matching products we currently have; stock is shown for each:"


def _products_in_question(text: str, products: list[Product]) -> list[Product]:
    named = [
        product
        for product in products
        if len(_normalize(product.name)) >= 3
        and _contains_phrase(text, product.name)
    ]
    if named:
        return named
    matches = []
    for aliases in _PRODUCT_ALIASES.values():
        if _has_any(text, aliases):
            matches.extend(
                product
                for product in products
                if _product_matches_alias(product, aliases)
            )
    return list({product.id: product for product in matches}.values())


def _products_mentioned_in_reply(text: str, products: list[Product]) -> list[Product]:
    normalized = _normalize(text)
    matches = [
        product
        for product in products
        if len(_normalize(product.name)) >= 3
        and _contains_phrase(normalized, product.name)
    ]
    return sorted(
        matches,
        key=lambda product: (
            normalized.find(_normalize(product.name)),
            -len(_normalize(product.name)),
        ),
    )


def _context_product(
    conversation: SupportConversation | None,
    products: list[Product],
    current_message_id: int | None,
    question: str = "",
) -> Product | None:
    if not conversation:
        return None
    normalized_question = _normalize(question)
    selection_index = (
        0
        if _has_any(normalized_question, ("first one", "the first", "number one", "option one"))
        else 1
        if _has_any(normalized_question, ("second one", "the second", "number two", "option two"))
        else None
    )
    history = SupportMessage.query.filter_by(
        conversation_id=conversation.id
    ).order_by(SupportMessage.id.desc())
    if current_message_id is not None:
        history = history.filter(SupportMessage.id < current_message_id)
    for previous in history.limit(24).all():
        text = _normalize(previous.body)
        if previous.sender_type == "customer" and _is_context_reset(text):
            return None
        if _is_bot_message(previous):
            mentioned = _products_mentioned_in_reply(previous.body, products)
            if mentioned:
                if selection_index is not None:
                    return mentioned[selection_index] if selection_index < len(mentioned) else None
                return mentioned[0] if len(mentioned) == 1 else None
        matches = _products_in_question(text, products)
        if matches:
            return matches[0]
    return None


def _variant_details(product: Product, question: str, currency: str) -> str:
    variants = product.active_variants
    if not variants:
        colors = [value.strip() for value in (product.color_options or "").split(",") if value.strip()]
        sizes = [value.strip() for value in (product.size_options or "").split(",") if value.strip()]
        options = []
        if colors:
            options.append("Colours recorded: " + ", ".join(colors[:8]))
        if sizes:
            options.append("Sizes recorded: " + ", ".join(sizes[:8]))
        if not options:
            return f"I don’t have colour or size options recorded for {product.name}."
        return f"Options for {product.name}: " + "; ".join(options) + "."

    color_request = next(
        (color for color in ("black", "white", "red", "blue", "pink", "brown", "green") if _contains_phrase(question, color)),
        None,
    )
    requested_size = next(
        (size for size in ("xs", "s", "small", "m", "medium", "l", "large", "xl", "xxl") if _contains_phrase(question, size)),
        None,
    )
    matching = variants
    if color_request:
        matching = [variant for variant in matching if color_request in _normalize(variant.color)]
    if requested_size:
        matching = [
            variant for variant in matching
            if requested_size in _normalize(variant.size)
        ]
    if not matching:
        matching = variants
        prefix = "I don’t see that exact option recorded. "
    else:
        prefix = ""
    options = []
    for variant in matching[:8]:
        available = max(
            0, (variant.stock_quantity or 0) - (variant.reserved_quantity or 0)
        )
        price = variant.effective_price_cents
        options.append(
            f"{variant.label}: "
            f"{'in stock (' + str(available) + ')' if available else 'unavailable'}"
            + (f", {money(price, currency)}" if price is not None else "")
        )
    return prefix + f"Options recorded for {product.name}: " + "; ".join(options) + "."


def _record_retrieval_trace(retrieval: KnowledgeRetrieval) -> None:
    trace = _ACTIVE_TRACE.get()
    if trace is None:
        return
    traced_matches = retrieval.ambiguous_matches or retrieval.matches
    trace["retrieved_faq_ids"] = [match.faq_id for match in traced_matches]
    trace["matches"] = [match.as_dict() for match in traced_matches]
    trace["confidence"] = (
        retrieval.matches[0].score if retrieval.matches else 0.0
    )
    trace["conflicts"] = [list(pair) for pair in retrieval.conflicts]
    if retrieval.ambiguous_matches:
        trace["fallback_reason"] = "ambiguous_knowledge"
        trace["response_source"] = "fallback"
    elif retrieval.conflicts:
        trace["fallback_reason"] = "conflicting_approved_knowledge"
        trace["response_source"] = "fallback"
    elif retrieval.matches:
        trace["resolved_faq_id"] = retrieval.matches[0].faq_id


def _mark_live_data_source(source: str) -> None:
    trace = _ACTIVE_TRACE.get()
    if trace is None:
        return
    trace["response_source"] = "live_data"
    sources = trace.setdefault("live_data_sources", [])
    if source not in sources:
        sources.append(source)


def _matched_faq_response(
    topic: str,
    question: str,
    *,
    conversation: SupportConversation | None = None,
    current_message_id: int | None = None,
    selected_faq_id: int | None = None,
) -> tuple[str, list[dict]] | None:
    try:
        retrieval = retrieve_knowledge(
            question,
            topic,
            selected_faq_id=selected_faq_id,
        )
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_bot_knowledge_retrieval_failed")
        trace = _ACTIVE_TRACE.get()
        if trace is not None:
            trace["fallback_reason"] = "knowledge_schema_unavailable"
            trace["response_source"] = "fallback"
        return None
    _record_retrieval_trace(retrieval)
    trace = _ACTIVE_TRACE.get()
    # Live catalogue, stock and delivery settings are authoritative for the
    # question already being answered. An unrelated near-tied FAQ must not
    # replace that useful answer with a topic-selection prompt.
    if retrieval.ambiguous_matches and trace is not None and trace.get("live_data_sources"):
        trace["fallback_reason"] = ""
        trace["clarification_candidates"] = []
        trace["needs_clarification"] = False
        return None
    answer = compose_knowledge_answer(question, retrieval)
    if not answer:
        return None
    if (
        trace is not None
        and not retrieval.conflicts
        and not retrieval.ambiguous_matches
        and trace.get("response_source") != "live_data"
    ):
        trace["response_source"] = "approved_knowledge"
    if retrieval.conflicts:
        return answer, [_HUMAN_REPLY]
    if retrieval.ambiguous_matches:
        choices = [
            {
                "label": match.title[:80] or match.question[:80],
                "message": match.question,
                "selected_faq_id": match.faq_id,
                "action": "reply",
            }
            for match in retrieval.ambiguous_matches
        ]
        return answer, choices

    action_type = retrieval.matches[0].action_type
    if action_type == "verify_order":
        return (
            "For privacy, I need to verify the order before sharing its status. "
            + support_order_detail_prompt("reference"),
            list(_RESOLUTION_REPLIES),
        )
    if action_type == "show_products":
        product_response = _product_answer(
            "products",
            question,
            conversation,
            current_message_id,
        )
        if product_response and not product_response[0].startswith(
            "Tell me the product name"
        ):
            _mark_live_data_source("product_catalogue")
            _mark_live_data_source("inventory")
            return product_response
        products = Product.query.filter_by(active=True).order_by(
            Product.name.asc()
        ).limit(5).all()
        if products:
            settings = _current_store_settings()
            _mark_live_data_source("product_catalogue")
            _mark_live_data_source("inventory")
            return (
                "Here are a few current products from the active catalogue:\n"
                + _bounded_list(
                    "Matching product cards:",
                    products,
                    settings.currency if settings else "KSh",
                    include_image=True,
                ),
                list(_TOPIC_REPLIES) + list(_RELATED_PRODUCT_REPLIES),
            )
        if product_response:
            return answer.rstrip() + "\n\n" + product_response[0], product_response[1]
    if action_type == "connect_to_agent":
        if "connect you with customer care" not in answer.lower():
            answer = (
                answer.rstrip()
                + "\n\nWould you like me to connect you with customer care?"
            )
        return answer, [_HUMAN_REPLY]
    if action_type == "call_support":
        contact_url = url_for("public.contact")
        if contact_url not in answer:
            answer = (
                answer.rstrip()
                + f"\n\nCall Fity Stores customer care: {contact_url}"
            )
        return answer, list(_TOPIC_REPLIES)
    return answer, list(_TOPIC_REPLIES)


def current_support_bot_trace() -> dict:
    if has_request_context():
        return dict(getattr(g, "support_bot_trace", {}) or {})
    return {}


def _record_unknown(question: str, conversation: SupportConversation | None) -> None:
    safe_question = redact_support_text(question, 1000)
    normalized = _normalize(safe_question)
    if len(normalized) < 3 or normalized == "shared an attachment":
        return
    question_hash = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    now = datetime.utcnow()
    try:
        existing = SupportBotUnknownQuestion.query.filter_by(
            question_hash=question_hash
        ).with_for_update().first()
        if existing:
            existing.question = safe_question
            existing.occurrences += 1
            existing.status = "new"
            existing.last_seen_at = now
            existing.last_conversation_id = conversation.id if conversation else None
            existing.reviewed_at = None
            existing.reviewed_by_admin_id = None
            return
        unknown = SupportBotUnknownQuestion()
        unknown.question_hash = question_hash
        unknown.question = safe_question
        unknown.occurrences = 1
        unknown.status = "new"
        unknown.first_seen_at = now
        unknown.last_seen_at = now
        unknown.last_conversation_id = conversation.id if conversation else None
        db.session.add(unknown)
        db.session.flush()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_bot_unknown_question_record_failed")


def redact_support_text(value: str, limit: int = 2000) -> str:
    safe_text = _PII_EMAIL_RE.sub("[email]", value or "")
    safe_text = _PII_ORDER_RE.sub("[order reference]", safe_text)
    safe_text = _PII_TRACKING_RE.sub("[tracking code]", safe_text)
    safe_text = _PII_SECRET_RE.sub("[private code]", safe_text)
    safe_text = _PII_PHONE_RE.sub("[phone]", safe_text)
    return " ".join(safe_text.split())[:limit]


def _normalise_public_phone(value: str | None) -> str:
    digits = re.sub(r"\D", "", value or "")
    if len(digits) == 10 and digits.startswith("0"):
        digits = "254" + digits[1:]
    if digits.startswith("254") and len(digits) == 12:
        return digits
    return digits if 8 <= len(digits) <= 15 else ""


def _display_public_phone(value: str | None) -> str:
    digits = re.sub(r"\D", "", value or "")
    if digits.startswith("254") and len(digits) == 12:
        return "0" + digits[3:]
    return (value or "").strip()


def _redact_support_answer(value: str, limit: int = 2000) -> str:
    """Redact customer PII while retaining explicitly configured public store contacts."""
    settings = _current_store_settings()
    public_numbers = []
    if settings:
        for source in (settings.whatsapp_number, settings.delivery_area):
            public_numbers.extend(
                match.group(0)
                for match in _PII_PHONE_RE.finditer(source or "")
            )
        display_number = _display_public_phone(settings.whatsapp_number)
        if display_number and _PII_PHONE_RE.search(display_number):
            public_numbers.append(display_number)

    safe_text = value or ""
    protected = []
    for index, number in enumerate(dict.fromkeys(public_numbers)):
        token = f"FITYPUBLICCONTACTTOKEN{index}END"
        if number in safe_text:
            safe_text = safe_text.replace(number, token)
            protected.append((token, number))
    safe_text = redact_support_text(safe_text, limit)
    for token, number in protected:
        safe_text = safe_text.replace(token, number)
    return safe_text

def _current_store_settings() -> ShopSettings | None:
    return ShopSettings.query.order_by(ShopSettings.id.asc()).first()


def _product_answer(
    topic: str,
    question: str,
    conversation: SupportConversation | None,
    current_message_id: int | None,
) -> tuple[str, list[dict]] | None:
    normalized = _normalize(question)
    aliases = _product_aliases_in_text(normalized)
    all_products = Product.query.filter_by(active=True).options(
        selectinload(Product.category),
        selectinload(Product.images),
        selectinload(Product.variants),
    ).order_by(Product.name.asc()).all()
    direct_matches = _products_in_question(normalized, all_products)
    product = direct_matches[0] if len(direct_matches) == 1 else None
    conversation_context = _conversation_context(conversation, current_message_id)
    prior_products = (
        _products_mentioned_in_reply(
            conversation_context.last_assistant.body,
            all_products,
        )
        if conversation_context.last_assistant
        else []
    )
    context_product = _context_product(
        conversation,
        all_products,
        current_message_id,
        question,
    )
    context_followup = (
        context_product
        if not direct_matches
        and _has_any(
            normalized,
            (
                "this", "these", "it", "those", "other", "more", "ones",
                "black", "white", "red", "blue", "pink", "brown", "green",
                "xs", "small", "medium", "large", "xl", "size", "more than one",
                "other colours", "other colors", "more pictures", "that one",
                "first one", "the first", "second one", "the second", "show me",
                "how much", "how many", "quantity", "where", "when",
            ),
        )
        else None
    )
    if not product and context_followup:
        product = context_followup

    if normalized in {"both", "both of them", "both please", "the two"}:
        settings = _current_store_settings()
        if len(prior_products) == 2:
            return (
                "Here are those products with their current details:\n"
                + _bounded_list(
                    "Current catalogue:",
                    prior_products,
                    settings.currency if settings else "KSh",
                ),
                list(_TOPIC_REPLIES),
            )
        if len(prior_products) > 2:
            return (
                "I found more than two products in that list. Which two should I "
                "compare? You can name them or choose the first and second.",
                list(_TOPIC_REPLIES),
            )
        if len(prior_products) == 1:
            return (
                "I only found one product in the previous list:\n"
                + _product_line(prior_products[0], settings.currency if settings else "KSh"),
                list(_TOPIC_REPLIES),
            )
        return (
            "Which products do you mean? Tell me their names or category and I’ll "
            "check the current catalogue.",
            list(_TOPIC_REPLIES),
        )

    if normalized in {"all", "all of them"}:
        settings = _current_store_settings()
        if prior_products:
            return (
                "Here are the products from that list with their current details:\n"
                + _bounded_list(
                    "Current catalogue:",
                    prior_products,
                    settings.currency if settings else "KSh",
                ),
                list(_TOPIC_REPLIES),
            )
        return (
            "Which products do you mean? Tell me a category or product names and "
            "I’ll check the current catalogue.",
            list(_TOPIC_REPLIES),
        )

    if _has_any(
        normalized,
        ("another product", "another one", "another item", "a different one", "different product"),
    ):
        if context_product:
            candidates = [
                item for item in all_products
                if item.id != context_product.id and _product_inventory(item) > 0
            ]
            if context_product.category_id:
                same_category = [
                    item for item in candidates
                    if item.category_id == context_product.category_id
                ]
                if same_category:
                    candidates = same_category
            settings = _current_store_settings()
            if candidates:
                return (
                    "Other currently available options:\n"
                    + _bounded_list(
                        "Current catalogue:",
                        candidates,
                        settings.currency if settings else "KSh",
                    ),
                    list(_TOPIC_REPLIES),
                )
            return (
                "I couldn’t find another active product currently in stock. "
                "You can browse the catalogue for updates: " + url_for("public.shop"),
                list(_TOPIC_REPLIES),
            )
        return (
            "Would you like another colour or size, or a different product? Tell me "
            "which item you mean and I’ll check the recorded options.",
            list(_TOPIC_REPLIES),
        )

    if _has_any(normalized, ("share", "send to someone", "send this product")) and _has_any(
        normalized, ("product", "item", "this", "it")
    ):
        share_product = product or context_product
        if share_product:
            return (
                "Share this product page: "
                + url_for("public.product_detail", slug=share_product.slug),
                list(_TOPIC_REPLIES),
            )
        return (
            "Open the product page and copy its link to share it. You can browse "
            "products here: " + url_for("public.shop"),
            list(_TOPIC_REPLIES),
        )

    if _has_any(normalized, ("cheaper", "cheap", "less expensive", "too expensive")) or (
        "expensive" in normalized
        and not _has_any(normalized, ("most expensive", "highest priced"))
    ):
        reference_product = product or context_product
        reference_prices = _product_prices(reference_product) if reference_product else []
        reference_price = min(reference_prices) if reference_prices else None
        candidates = [
            item
            for item in all_products
            if _product_inventory(item) > 0
            and _product_prices(item)
            and (
                reference_price is None
                or (
                    reference_product is not None
                    and
                    item.id != reference_product.id
                    and min(_product_prices(item)) < reference_price
                )
            )
        ]
        candidates.sort(key=lambda item: min(_product_prices(item)))
        settings = _current_store_settings()
        if candidates:
            return (
                _bounded_list(
                    "Currently available lower-priced options:",
                    candidates,
                    settings.currency if settings else "KSh",
                ),
                list(_TOPIC_REPLIES),
            )
        return (
            "I couldn’t find a lower-priced product currently in stock with a "
            "recorded price. You can browse the catalogue for current options: "
            + url_for("public.shop"),
            list(_TOPIC_REPLIES),
        )

    if "popular" in normalized or "surprise" in normalized:
        candidates = [item for item in all_products if _product_inventory(item) > 0]
        settings = _current_store_settings()
        if candidates:
            return (
                "Popularity isn’t recorded in the catalogue, but these products are "
                "currently available:\n"
                + _bounded_list(
                    "Current products:",
                    candidates,
                    settings.currency if settings else "KSh",
                ),
                list(_TOPIC_REPLIES),
            )
        return (
            "I couldn’t find products currently in stock. You can check the catalogue "
            "for updates: " + url_for("public.shop"),
            list(_TOPIC_REPLIES),
        )

    if _has_any(
        normalized,
        (
            "i want to shop", "i want to buy", "start shopping",
            "how do i shop", "how to shop", "how do i buy",
        ),
    ):
        return (
            "Browse the current product catalogue here: "
            + url_for("public.shop")
            + ". Tell me which item you’re interested in and I’ll check its current details.",
            list(_TOPIC_REPLIES),
        )

    if "cheapest" in normalized:
        candidates = [
            item for item in all_products
            if _product_prices(item) and _product_inventory(item) > 0
        ]
        if candidates:
            chosen = min(candidates, key=lambda item: min(_product_prices(item)))
            settings = _current_store_settings()
            return (
                "The lowest-priced currently available product is:\n"
                + _product_line(chosen, settings.currency if settings else "KSh"),
                list(_TOPIC_REPLIES) + list(_RELATED_PRODUCT_REPLIES),
            )
    if "most expensive" in normalized or "highest priced" in normalized:
        candidates = [item for item in all_products if _product_prices(item)]
        if candidates:
            chosen = max(candidates, key=lambda item: max(_product_prices(item)))
            settings = _current_store_settings()
            return (
                "The highest-priced active product is:\n"
                + _product_line(chosen, settings.currency if settings else "KSh"),
                list(_TOPIC_REPLIES),
            )
        if _has_any(
            normalized,
            (
                "order number", "order reference", "confirmation email",
                "confirmation page", "where can i find my order",
                "where do i find my order",
            ),
        ):
            return (
                "Your order reference is shown on the confirmation page and in the "
                "confirmation email. You can also find it in the Orders area of your "
                "FityStores account.",
                list(_TOPIC_REPLIES),
            )
    if _has_any(normalized, ("new arrival", "new arrivals", "just arrived", "latest products")):
        candidates = sorted(
            [item for item in all_products if _product_inventory(item) > 0],
            key=lambda item: (item.created_at or datetime.min, item.id),
            reverse=True,
        )
        settings = _current_store_settings()
        if candidates:
            return (
                _bounded_list(
                    "These are the most recently added available products:",
                    candidates,
                    settings.currency if settings else "KSh",
                ),
                list(_TOPIC_REPLIES),
            )
    if _has_any(normalized, ("discount", "discounts", "on sale", "special offer", "offers")):
        candidates = [
            item for item in all_products
            if _product_is_discounted(item) and _product_inventory(item) > 0
        ]
        settings = _current_store_settings()
        if candidates:
            return (
                _bounded_list(
                    "Current discounted products from the active catalogue:",
                    candidates,
                    settings.currency if settings else "KSh",
                ),
                list(_TOPIC_REPLIES),
            )
        return (
            "I couldn’t find an active discount in the current product catalogue. "
            "You can check the shop for current prices.",
            list(_TOPIC_REPLIES),
        )
    if _has_any(
        normalized,
        (
            "what products", "what do you have", "show me your products",
            "show me products", "products do you sell", "product catalogue",
            "all products",
        ),
    ):
        candidates = all_products
        settings = _current_store_settings()
        if candidates:
            return (
                _bounded_list(
                    "Available products in the current catalogue:",
                    candidates,
                    settings.currency if settings else "KSh",
                ),
                list(_TOPIC_REPLIES),
            )
        return (
            "There are no active products in the catalogue right now. Please check "
            "again later or contact customer care.",
            list(_TOPIC_REPLIES),
        )
    if _has_any(normalized, ("recommend", "recommendation", "suggest a product", "suggest something")):
        candidates = [item for item in all_products if _product_inventory(item) > 0]
        settings = _current_store_settings()
        if candidates:
            return (
                "Here are a few products currently in stock. Tell me your preferred "
                "category, colour, size or budget for a more specific suggestion:\n"
                + "\n".join(
                    "• " + _product_line(item, settings.currency if settings else "KSh")
                    for item in candidates[:3]
                ),
                list(_TOPIC_REPLIES),
            )

    if topic != "products" and not aliases and not direct_matches and not product:
        return None
    if not direct_matches and not product:
        product = context_product if _has_any(
            normalized,
            ("this product", "this one", "it", "these", "more pictures", "other colours", "other colors"),
        ) else None
    if product:
        settings = _current_store_settings()
        currency = settings.currency if settings else "KSh"
        if _has_any(normalized, ("restock", "back in stock", "when will", "when")):
            return (
                f"I don’t have a confirmed restock date recorded for {product.name}. "
                "I can connect you with customer care to check.",
                [_HUMAN_REPLY],
            )
        if _has_any(normalized, ("how many", "quantity", "more than one", "how much can i order")):
            available = _product_inventory(product)
            if available:
                return (
                    f"The catalogue currently shows {available} unit"
                    f"{'s' if available != 1 else ''} available across the recorded options "
                    f"for {product.name}. Stock can differ by size or colour; choose your "
                    "option on the product page to see its current quantity: "
                    + url_for("public.product_detail", slug=product.slug),
                    list(_TOPIC_REPLIES),
                )
            return (
                f"{product.name} is currently unavailable according to the inventory. "
                "I don’t have a confirmed restock date recorded.",
                list(_TOPIC_REPLIES),
            )
        if _has_any(normalized, ("colour", "colours", "color", "colors", "size", "sizes", "black", "white", "red", "blue")):
            return (
                _variant_details(product, normalized, currency)
                + f"\nProduct page: {url_for('public.product_detail', slug=product.slug)}",
                list(_TOPIC_REPLIES),
            )
        return (
            _bounded_list(
                _product_listing_intro(question, aliases, [product]),
                [product],
                currency,
                include_image=_has_any(
                    normalized,
                    ("picture", "pictures", "photo", "photos", "image", "images", "show me"),
                ),
            ),
            list(_TOPIC_REPLIES),
        )
    if direct_matches or aliases:
        settings = _current_store_settings()
        candidates = direct_matches or [
            item for item in all_products
            if any(_product_matches_alias(item, _PRODUCT_ALIASES[alias]) for alias in aliases)
        ]
        if candidates:
            include_image = _has_any(
                normalized,
                ("picture", "pictures", "photo", "photos", "image", "images", "show me"),
            )
            return (
                _bounded_list(
                    _product_listing_intro(question, aliases, candidates),
                    candidates,
                    settings.currency if settings else "KSh",
                    include_image=include_image,
                ),
                list(_TOPIC_REPLIES) + list(_RELATED_PRODUCT_REPLIES),
            )
        if aliases:
            category_label = ", ".join(aliases)
            return (
                f"I couldn’t find an active product matching {category_label} in the "
                "current catalogue. I won’t promise availability or a restock date.",
                list(_TOPIC_REPLIES),
            )
    if topic == "products" and _has_any(normalized, _PRODUCT_INTENT_TERMS):
        return (
            "Tell me the product name or paste its product-page link, and I’ll check "
            "the current price, stock and recorded options.",
            list(_TOPIC_REPLIES),
        )
    return None


def _payment_answer(question: str):
    normalized = _normalize(question)
    status_check = _has_any(normalized, _PAYMENT_STATUS_QUESTION_TERMS)
    if status_check:
        return (
            "For privacy, I need to verify the order before I can share its payment "
            "status. " + support_order_detail_prompt("reference"),
            list(_RESOLUTION_REPLIES),
        )
    if _has_any(normalized, ("click pay", "clicked pay", "press pay", "paid by clicking")):
        return (
            "Clicking Pay does not by itself confirm a successful payment. I can only "
            "confirm payment from the verified status recorded for your order. "
            + support_order_detail_prompt("reference"),
            [],
        )
    if _has_any(normalized, ("failed", "fail", "fails", "no prompt", "not received the prompt", "haven t received", "no stk prompt", "wrong phone", "wrong number")):
        return (
            "A failed M-Pesa STK attempt is not a confirmed payment. Check the phone "
            "number entered at checkout and your phone’s network. If money was deducted "
            "or the result is uncertain, keep your cart and don’t make another payment "
            "until customer care verifies it.",
            [_HUMAN_REPLY],
        )
    if _has_any(normalized, ("stk", "stk push", "mpesa prompt", "m pesa prompt")):
        return (
            "At checkout, choose M-Pesa STK Push and enter the phone number that should "
            "receive the prompt. Review the amount and complete the prompt on your phone; "
            "never share your M-Pesa PIN in chat. The order is paid only after the payment "
            "status is verified and recorded.",
            list(_TOPIC_REPLIES),
        )
    if _has_any(normalized, ("cash", "cash on delivery")):
        return (
            "The payment methods available for your items are shown during checkout. "
            "If cash is not listed there, contact customer care to confirm before ordering.",
            [_HUMAN_REPLY],
        )
    faq_answer = _matched_faq_response("payments", question)
    if faq_answer:
        return faq_answer
    settings = _current_store_settings()
    instructions = (settings.payment_instructions or "").strip() if settings else ""
    if instructions:
        _mark_live_data_source("payment_settings")
        return (
            "Payment instructions currently saved by FityStores:\n"
            + instructions
            + "\nA payment is confirmed only when its verified status is recorded for "
            "the order; a prompt or Pay button alone is not confirmation.",
            list(_TOPIC_REPLIES),
        )
    return (
        "The payment methods available for your items are shown during checkout. "
        "A payment is confirmed only from the verified status recorded for your order.",
        list(_TOPIC_REPLIES),
    )


def _delivery_answer(question: str):
    normalized = _normalize(question)
    settings = _current_store_settings()
    if not settings:
        return (
            "I can’t access the store’s current delivery settings right now. "
            "I can connect you with customer care to confirm the details.",
            [_HUMAN_REPLY],
        )
    if _has_any(normalized, ("track delivery", "delivery tracking", "track my delivery")):
        return (
            "For privacy, I need to verify your order before checking its progress. "
            + support_order_detail_prompt("reference"),
            [],
        )
    if _has_any(normalized, ("how long", "today", "when will", "delivery time", "how soon")):
        faq_answer = _matched_faq_response("delivery", question)
        if faq_answer:
            return faq_answer
        return (
            "I don’t have a confirmed delivery timeline for your address recorded in the "
            "store settings. Please ask customer care to confirm before placing the order.",
            [_HUMAN_REPLY],
        )
    if _has_any(normalized, ("will the delivery person call", "will they call", "call me before delivery")):
        faq_answer = _matched_faq_response("delivery", question)
        if faq_answer:
            return faq_answer
        return (
            "The store settings don’t specify whether the delivery person will call. "
            "Please confirm this with customer care before the delivery.",
            [_HUMAN_REPLY],
        )
    details = []
    if settings.delivery_area:
        delivery_area = settings.delivery_area.strip()
        display_phone = _display_public_phone(settings.whatsapp_number)
        if display_phone:
            delivery_area = re.sub(r"\[phone\]", display_phone, delivery_area, flags=re.I)
        else:
            delivery_area = re.sub(
                r"\s*(?:or\s+)?(?:by\s+)?(?:calling|call)\s+\[phone\]",
                "",
                delivery_area,
                flags=re.I,
            )
            delivery_area = re.sub(r"\[phone\]", "", delivery_area, flags=re.I)
        whatsapp_digits = _normalise_public_phone(settings.whatsapp_number)
        if whatsapp_digits and re.search(r"\bwhatsapp\b", delivery_area, re.I):
            delivery_area = re.sub(
                r"\bwhatsapp\b",
                f"WhatsApp (https://wa.me/{whatsapp_digits})",
                delivery_area,
                count=1,
                flags=re.I,
            )
        delivery_area = re.sub(r"\s{2,}", " ", delivery_area).strip(" ,;.")
        if delivery_area:
            details.append("Delivery area: " + delivery_area)
    if settings.delivery_fee_cents is not None:
        details.append(
            "Listed delivery fee: "
            + money(settings.delivery_fee_cents, settings.currency)
            + ". The fee still needs to be confirmed for your address and order."
        )
    else:
        details.append(
            "No delivery fee is currently listed; customer care will confirm whether "
            "one applies to your address and order."
        )
    if _has_any(normalized, ("collect", "collection", "pick up", "pickup")):
        if settings.public_location:
            details.append("Collection location: " + settings.public_location.strip())
        if settings.collection_instructions:
            details.append("Collection instructions: " + settings.collection_instructions.strip())
    _mark_live_data_source("delivery_settings")
    answer = "\n".join(details)
    faq_answer = _matched_faq_response("delivery", question)
    if faq_answer:
        if faq_answer[0].startswith("I found conflicting approved information"):
            return faq_answer
        if faq_answer[0] not in answer:
            answer += "\n" + faq_answer[0]
        return answer, faq_answer[1]
    return answer, list(_TOPIC_REPLIES)


def _account_answer(question: str):
    normalized = _normalize(question)
    if _has_any(
        normalized,
        (
            "forgot password", "forgot my password", "reset password",
            "reset my password", "change password",
        ),
    ):
        return (
            "To reset your password, open "
            f"{url_for('customer.forgot_password')} and request a reset link for your "
            "verified account email. The link is time-limited.",
            list(_TOPIC_REPLIES),
        )
    if _has_any(normalized, ("log out", "logout", "sign out")):
        return (
            "Use the account menu and choose Log out. If you’re on a shared device, "
            "close the browser after signing out.",
            list(_TOPIC_REPLIES),
        )
    if _has_any(
        normalized,
        (
            "previous orders", "order history", "my orders", "change phone",
            "change email", "delivery address", "update my email",
            "shipping address", "update my phone", "update my account",
        ),
    ):
        return (
            "Sign in and open your FityStores account to review available profile and "
            "order options: " + url_for("customer.dashboard"),
            list(_TOPIC_REPLIES),
        )
    if _has_any(normalized, ("create an account", "register", "sign up", "log in", "login", "sign in")):
        return (
            "Open the FityStores sign-in page to create an account or sign in: "
            + url_for("customer.login"),
            list(_TOPIC_REPLIES),
        )
    return None


def _known_static_answer(topic: str, question: str):
    normalized = _normalize(question)
    if topic == "orders":
        if _has_any(normalized, ("i need help with an order", "order question", "help with my order")):
            return (
                "I can help with a new order or check an order you already placed. "
                "Choose one of these options:",
                list(_ORDER_GUIDANCE_REPLIES),
            )
        if _has_any(normalized, ("without creating an account", "without an account", "as a guest")):
            return (
                "Checkout requires an active FityStores account with a verified email. "
                "Create an account or sign in, verify your email, then continue to checkout: "
                + url_for("customer.login", next=url_for("public.checkout")),
                list(_TOPIC_REPLIES),
            )
        if _has_any(normalized, ("how do i know", "what happens after", "after i place", "after placing")):
            return (
                "After checkout, check the order confirmation page and email, and review "
                "the order in your account. Payment is confirmed only when its verified "
                "status is recorded; later progress updates appear with the order.",
                list(_TOPIC_REPLIES),
            )
        if _has_any(normalized, ("place an order", "new order", "how to order", "buy something", "add to cart", "change quantity", "remove from cart", "checkout", "multiple products", "several products", "order more than one")):
            return (
                "Browse the shop, open a product page, choose any available options and "
                "add it to your cart. Review quantities in the cart, then continue to "
                "checkout to enter the required order and payment details. Start here: "
                + url_for("public.shop"),
                list(_TOPIC_REPLIES),
            )
        if _has_any(normalized, ("order status", "where is my order", "track", "tracking", "order confirmed", "has my order", "order number", "receipt", "order received", "cancel my order", "change my order", "already placed", "placed an order", "existing order")):
            return (
                "For privacy, I need to verify the order before sharing its status. "
                + support_order_detail_prompt("reference"),
                [],
            )
        if _has_any(normalized, ("confirmation email", "order email", "received my order")):
            return (
                "Check your order confirmation email and the Orders area in your account. "
                "A payment or order is confirmed only when the corresponding status is "
                "recorded for your order.",
                list(_TOPIC_REPLIES),
            )
    if topic == "returns" or _has_any(
        normalized,
        (
            "return", "refund", "exchange", "wrong product", "damaged",
            "money back", "give me my money",
        ),
    ):
        if _has_any(
            normalized,
            (
                "return", "refund", "exchange", "wrong product", "damaged",
                "money back", "give me my money",
            ),
        ):
            return (
                "Please follow the current FityStores Returns and Refunds policy: "
                + url_for("public.returns_policy")
                + ". If you share your order details, customer care can review your case.",
                [_HUMAN_REPLY],
            )
    if topic == "general" and _has_any(
        normalized,
        (
            "contact", "located", "location", "where are you", "mko wapi",
            "open today", "opening hours", "physical shop", "genuine",
            "authentic", "phone number", "whatsapp", "email address",
        ),
    ):
        settings = _current_store_settings()
        details = []
        if settings and settings.public_location:
            details.append("Location: " + settings.public_location.strip())
        if settings and settings.whatsapp_number:
            number = re.sub(r"\D", "", settings.whatsapp_number)
            if number.startswith("0"):
                number = "254" + number[1:]
            if number:
                details.append(f"WhatsApp: https://wa.me/{number}")
        if settings and settings.contact_email:
            details.append("Email: " + settings.contact_email.strip())
        details.append("For other questions, use the contact page: " + url_for("public.contact"))
        if _has_any(normalized, ("open today", "opening hours")):
            details.append("Opening hours are not recorded in the store settings.")
        if _has_any(normalized, ("physical shop",)):
            details.append("The store settings do not confirm a walk-in shop; contact us before visiting.")
        if _has_any(normalized, ("genuine", "authentic")):
            details.append(
                "I don’t have an approved product-authenticity statement recorded; "
                "please ask customer care."
            )
        return "\n".join(details), list(_TOPIC_REPLIES)
    if topic == "general" and _has_any(
        normalized, ("what is fitystores", "about fitystores", "what is fity stores")
    ):
        settings = _current_store_settings()
        shop_name = settings.shop_name if settings else "FityStores"
        return (
            f"{shop_name} is this online store. Browse the current catalogue here: "
            + url_for("public.shop"),
            list(_TOPIC_REPLIES),
        )
    return None


def _unknown_fallback(
    fallback_count: int,
) -> tuple[str, list[dict]]:
    attempt = fallback_count + 1
    if attempt == 1:
        body = (
            "Sorry, I didn’t quite understand that. I won’t guess—could you rephrase "
            "it or tell me if it’s about a product, order, payment or delivery? If "
            "you’d prefer a person, I can connect you with customer care."
        )
    elif attempt == 2:
        body = (
            "I’m still not sure what you mean. Could you add one detail, or choose "
            "a little more detail about what you need? If you’d prefer a person, I "
            "can connect you with customer care."
        )
    elif attempt == 3:
        body = (
            "I’m having trouble understanding. Would you like me to connect you with "
            "customer care, or would you prefer to rephrase? I won’t take action on "
            "an order or payment from an unclear message."
        )
    else:
        body = (
            "I’m still not understanding this question. Try different wording or "
            "tell me one more detail. If you’d rather speak with a person, I can "
            "connect you with customer care."
        )
    return body, [_HUMAN_REPLY]


def _contextual_answer(
    question: str,
    topic: str,
    conversation: SupportConversation | None,
    current_message_id: int | None,
) -> tuple[str, list[dict]] | None:
    normalized = _normalize(question)
    context = _conversation_context(conversation, current_message_id)

    if normalized in _AFFIRMATIVE_RESPONSES:
        if _assistant_offered_handover(context):
            return (
                "I’ll connect you with customer care so a person can assist.",
                [_HUMAN_REPLY],
            )
        if context.last_assistant:
            products = Product.query.filter_by(active=True).options(
                selectinload(Product.category),
                selectinload(Product.images),
                selectinload(Product.variants),
            ).order_by(Product.name.asc()).all()
            mentioned = _products_mentioned_in_reply(
                context.last_assistant.body,
                products,
            )
            if len(mentioned) == 1 and _has_any(
                _normalize(context.last_assistant.body),
                ("price", "availability", "in stock", "size", "colour", "color"),
            ):
                return _product_answer(
                    "products",
                    f"price for {mentioned[0].name}",
                    conversation,
                    current_message_id,
                )
            if len(mentioned) > 1:
                return (
                    "Which product would you like me to check? You can name it or say "
                    "“the first one” or “the second one.”",
                    list(_TOPIC_REPLIES),
                )
        return (
            "Okay. What would you like me to check next? A yes by itself won’t place "
            "an order or confirm or start a payment.",
            list(_TOPIC_REPLIES),
        )

    if normalized in _NEGATIVE_RESPONSES:
        return (
            "No problem. You can rephrase your question or type “I need help” to see "
            "the support topics whenever you’re ready.",
            list(_TOPIC_REPLIES),
        )

    if (
        _has_any(normalized, _CORRECTION_PHRASES)
        and not _product_aliases_in_text(normalized)
        and not _has_any(normalized, _PRODUCT_INTENT_TERMS)
        and not _has_any(
            normalized,
            ("another", "different one", "that one", "this one", "first one", "second one"),
        )
        and _topic_for_question(topic, normalized) == topic
    ):
        return (
            "Thanks for clarifying. Please tell me the product, order, payment or "
            "delivery detail you meant, and I’ll check that instead.",
            list(_TOPIC_REPLIES),
        )

    if _has_any(normalized, _REPEAT_PHRASES) or normalized in {
        "tell me more", "more details", "more information",
    }:
        if context.fallback_count:
            return (
                "Let’s try a different approach. Please name the product, or type "
                "“I need help” to see the support topics.",
                list(_TOPIC_REPLIES),
            )
        if context.last_assistant:
            step = support_order_detail_step(context.last_assistant.body)
            if step:
                return support_order_detail_prompt(step), []
            products = Product.query.filter_by(active=True).options(
                selectinload(Product.category),
                selectinload(Product.images),
                selectinload(Product.variants),
            ).order_by(Product.name.asc()).all()
            product = _context_product(
                conversation,
                products,
                current_message_id,
                question,
            )
            if product:
                answer = _product_answer(
                    "products",
                    f"price for {product.name}",
                    conversation,
                    current_message_id,
                )
                if answer:
                    return answer
            previous_answer = " ".join(context.last_assistant.body.split())
            return (
                "In short: " + previous_answer[:700],
                list(_TOPIC_REPLIES),
            )
        return (
            "What would you like me to explain? You can ask about products, orders, "
            "payments or delivery.",
            list(_TOPIC_REPLIES),
        )

    if normalized in {"where", "where is it", "where is that", "where can i find it"}:
        if context.last_topic == "delivery":
            return _delivery_answer("where do you deliver?")
        if context.last_topic in {"orders", "payments"}:
            return (
                "I can check an order or payment only after verifying it. "
                + support_order_detail_prompt("reference"),
                [],
            )
        products = Product.query.filter_by(active=True).options(
            selectinload(Product.category),
            selectinload(Product.images),
            selectinload(Product.variants),
        ).order_by(Product.name.asc()).all()
        product = _context_product(
            conversation,
            products,
            current_message_id,
            question,
        )
        if product:
            return _product_answer(
                "products",
                f"show me {product.name}",
                conversation,
                current_message_id,
            )
        if context.last_topic == "general":
            answer = _known_static_answer("general", "where are you located?")
            if answer:
                return answer
        return (
            "Where would you like to know about—our store, delivery, an order or a "
            "product?",
            list(_TOPIC_REPLIES),
        )

    if normalized in {"when", "when is it", "when will it", "how soon"}:
        if context.last_topic == "delivery":
            return _delivery_answer("how long does delivery take?")
        if context.last_topic in {"orders", "payments"}:
            return (
                "I can check the order or payment progress after verifying your order. "
                + support_order_detail_prompt("reference"),
                [],
            )
        products = Product.query.filter_by(active=True).options(
            selectinload(Product.category),
            selectinload(Product.images),
            selectinload(Product.variants),
        ).order_by(Product.name.asc()).all()
        product = _context_product(
            conversation,
            products,
            current_message_id,
            question,
        )
        if product:
            return (
                f"I don’t have a confirmed restock date recorded for {product.name}.",
                [_HUMAN_REPLY],
            )
        return (
            "When would you like to know about—delivery, an order, or a product restock?",
            list(_TOPIC_REPLIES),
        )

    if normalized in {"same", "same one", "same thing"}:
        return (
            "Do you mean the same product or the same quantity? Please clarify so I "
            "don’t change or assume anything.",
            list(_TOPIC_REPLIES),
        )
    if normalized == "another":
        return (
            "Do you mean another colour or size, or a different product?",
            list(_TOPIC_REPLIES),
        )

    if _has_any(
        normalized,
        (
            "that one", "this one", "the first", "first one", "the second",
            "second one", "both", "all", "all of them", "the two",
            "another product", "another one", "another item",
            "a different one", "show me",
        ),
    ):
        answer = _product_answer(
            "products",
            question,
            conversation,
            current_message_id,
        )
        if answer:
            _mark_live_data_source("product_catalogue")
            _mark_live_data_source("inventory")
            return answer
        if _has_any(normalized, ("that one", "this one", "the first", "first one", "the second", "second one")):
            return (
                "Which product do you mean? Please name it or tell me its category "
                "so I can check the right item.",
                list(_TOPIC_REPLIES),
            )

    return None


def _answer_support_question(
    topic: str,
    question: str,
    *,
    conversation: SupportConversation | None = None,
    current_message_id: int | None = None,
    selected_faq_id: int | None = None,
    _allow_multi_intent: bool = True,
) -> tuple[str, list[dict]]:
    normalized = _normalize(question)
    if not normalized:
        return "Tell me what you would like help with.", []
    if selected_faq_id is not None:
        selected_answer = _matched_faq_response(
            topic,
            question,
            conversation=conversation,
            current_message_id=current_message_id,
            selected_faq_id=selected_faq_id,
        )
        if selected_answer:
            return selected_answer
    if support_human_handover_cancel_requested(question):
        name = (
            support_conversation_customer_name(conversation)
            if conversation
            else ""
        )
        thanks = f"Thanks for letting me know, {name}." if name else "Thanks for letting me know."
        return (
            f"{thanks} I’m glad I could help. I won’t connect you to an agent. "
            "I’m here if you need anything else.",
            [],
        )
    if support_human_handover_requested(
        question,
        conversation=conversation,
        current_message_id=current_message_id,
    ):
        trace = _ACTIVE_TRACE.get()
        if trace is not None:
            trace["escalated"] = True
        name = (
            support_conversation_customer_name(conversation)
            if conversation
            else ""
        )
        name_prefix = f"{name}, " if name else ""
        return (
            f"{name_prefix}I’m sorry you need extra help. I’ll connect you with "
            "customer care so a person can assist.",
            [_HUMAN_REPLY],
        )
    if _is_broad_help_request(question):
        return _HELP_MENU_ANSWER, list(_HELP_MENU_REPLIES)

    name_introduction = _customer_name_introduction(question)
    if name_introduction:
        return name_introduction, list(_TOPIC_REPLIES)

    if _allow_multi_intent:
        segments = segment_customer_message(question)
        if len(segments) > 1:
            multi_answer = _answer_multi_intent_message(
                topic,
                question,
                segments,
                conversation=conversation,
                current_message_id=current_message_id,
            )
            if multi_answer:
                return multi_answer

    resolved_topic = _topic_for_question(topic, normalized)
    if resolved_topic == "general":
        inferred_topic = detect_intent(question, topic)
        if inferred_topic != "general":
            resolved_topic = inferred_topic
    trace = _ACTIVE_TRACE.get()
    if trace is not None:
        trace["topic"] = resolved_topic
        trace["detected_intent"] = detect_intent(question, resolved_topic)
        trace["language"] = detect_language(question)
    order_status_question = (
        resolved_topic == "orders"
        and (
            _has_any(normalized, _ORDER_STATUS_TERMS)
            or (
                _has_any(normalized, _ORDER_CONTEXT_TERMS)
                and _has_any(normalized, _ORDER_ISSUE_TERMS)
            )
        )
        and not _has_any(
            normalized,
            (
                "how do i know", "how can i know", "where can i find",
                "how do i find", "what happens after", "after i place",
                "after placing",
            ),
        )
    )
    payment_status_question = _has_any(
        normalized, _PAYMENT_STATUS_QUESTION_TERMS
    )
    if order_status_question or payment_status_question:
        return (
            "For privacy, I need to verify the order before sharing its status. "
            + support_order_detail_prompt("reference"),
            list(_RESOLUTION_REPLIES) if payment_status_question else [],
        )

    if _has_any(normalized, ("delivery address", "shipping address")) and _has_any(
        normalized, ("change", "update", "edit")
    ):
        account_answer = _account_answer(question)
        if account_answer:
            return account_answer

    contextual_answer = _contextual_answer(
        question,
        resolved_topic,
        conversation,
        current_message_id,
    )
    if contextual_answer:
        return contextual_answer

    conversational_answer = _conversational_answer(
        question,
        conversation,
        current_message_id,
    )
    if conversational_answer:
        return conversational_answer

    if resolved_topic == "products":
        product_answer = _product_answer(
            resolved_topic,
            question,
            conversation,
            current_message_id,
        )
        if product_answer:
            if product_answer[0].startswith("Tell me the product name"):
                faq_answer = _matched_faq_response(
                    "products",
                    question,
                    conversation=conversation,
                    current_message_id=current_message_id,
                )
                if faq_answer:
                    return faq_answer
            _mark_live_data_source("product_catalogue")
            _mark_live_data_source("inventory")
            return product_answer
        faq_answer = _matched_faq_response(
            "products",
            question,
            conversation=conversation,
            current_message_id=current_message_id,
        )
        if faq_answer:
            return faq_answer

    if resolved_topic == "payments":
        return _payment_answer(question)
    if resolved_topic == "delivery":
        return _delivery_answer(question)

    account_answer = _account_answer(question)
    if account_answer:
        return account_answer

    if (
        resolved_topic == "general"
        and _has_any(
            normalized,
            ("contact", "located", "location", "where are you", "phone number", "whatsapp", "email address"),
        )
        and not _has_any(normalized, ("opening hours", "open today", "physical shop", "genuine", "authentic"))
    ):
        contact_answer = _known_static_answer(resolved_topic, question)
        if contact_answer:
            return contact_answer

    if resolved_topic in {"orders", "returns", "general"}:
        faq_answer = _matched_faq_response(
            resolved_topic,
            question,
            conversation=conversation,
            current_message_id=current_message_id,
        )
        if faq_answer:
            return faq_answer

    static_answer = _known_static_answer(resolved_topic, question)
    if static_answer:
        return static_answer

    context = _conversation_context(conversation, current_message_id)
    if trace is not None:
        trace["response_source"] = "fallback"
        trace["fallback_reason"] = "unknown_question"
    _record_unknown(question, conversation)
    return _unknown_fallback(context.fallback_count)


def _answer_multi_intent_message(
    topic: str,
    original_message: str,
    segments: tuple[str, ...],
    *,
    conversation: SupportConversation | None,
    current_message_id: int | None,
) -> tuple[str, list[dict]] | None:
    parent_trace = _ACTIVE_TRACE.get()
    segment_details = []
    answer_parts: list[tuple[str, str]] = []
    quick_replies: list[dict] = []
    seen_segments: dict[str, int] = {}
    prior_detail_by_key = {}
    seen_answers = set()
    seen_faq_ids = set()
    flattened_matches = []
    retrieved_faq_ids = []
    live_data_sources = []
    conflict_pairs = []
    confidence_scores = []
    previous_message_segments = []
    unresolved_count = 0
    processed_count = 0
    has_approved_match = False
    has_escalated = False

    for index, segment in enumerate(segments):
        redacted_segment = redact_support_text(segment)
        segment_key = normalized_text(redacted_segment)
        prior_index = seen_segments.get(segment_key)
        if prior_index is not None:
            prior_detail = prior_detail_by_key.get(segment_key, {})
            segment_details.append(
                {
                    "text": redacted_segment,
                    "resolved_intents": prior_detail.get("resolved_intents", []),
                    "candidate_matches": prior_detail.get("candidate_matches", []),
                    "unresolved": prior_detail.get("unresolved", False),
                    "reason": "duplicate_segment",
                    "answer_returned": prior_detail.get("answer_returned", ""),
                    "duplicate_of": prior_index,
                    "live_data_sources": prior_detail.get("live_data_sources", []),
                    "conflicts": prior_detail.get("conflicts", []),
                    "needs_clarification": prior_detail.get(
                        "needs_clarification",
                        False,
                    ),
                }
            )
            continue
        seen_segments[segment_key] = index
        processed_count += 1

        segment_trace: dict[str, Any] = {
            "topic": topic,
            "detected_intent": detect_intent(segment, topic),
            "language": detect_language(segment),
            "confidence": 0.0,
            "retrieved_faq_ids": [],
            "matches": [],
            "live_data_sources": [],
            "response_source": "template",
            "fallback_reason": "",
            "resolved_faq_id": None,
            "conflicts": [],
            "escalated": False,
        }
        normalized_segment = normalized_text(segment)
        segment_words = set(normalized_segment.split())
        context_used = bool(
            previous_message_segments
            and (
                (
                    len(segment_words) <= 6
                    and bool(
                        segment_words
                        & {"it", "they", "them", "these", "those", "this", "that", "one"}
                    )
                )
                or normalized_segment in {
                    "how much",
                    "how many",
                    "what price",
                    "and price",
                    "price",
                }
            )
        )
        context_segments = (
            previous_message_segments[-1:] if context_used else []
        )
        question_for_answer = " ".join(context_segments + [segment])
        trace_token = _ACTIVE_TRACE.set(segment_trace)
        try:
            answer, replies = _answer_support_question(
                topic,
                question_for_answer,
                conversation=conversation,
                current_message_id=current_message_id,
                _allow_multi_intent=False,
            )
        finally:
            _ACTIVE_TRACE.reset(trace_token)

        reason = str(segment_trace.get("fallback_reason") or "")
        is_unknown = reason == "unknown_question"
        is_ambiguous = reason == "ambiguous_knowledge"
        is_conflicted = reason == "conflicting_approved_knowledge"
        unresolved = is_unknown or is_ambiguous or is_conflicted
        if unresolved:
            unresolved_count += 1

        segment_matches = segment_trace.get("matches", [])
        segment_resolved_ids = []
        if not is_ambiguous and not is_conflicted:
            segment_resolved_ids = [
                candidate["id"]
                for candidate in segment_matches
                if isinstance(candidate.get("id"), int)
            ]
        if segment_resolved_ids:
            has_approved_match = True
        for faq_id in segment_trace.get("retrieved_faq_ids", []):
            if isinstance(faq_id, int) and faq_id not in retrieved_faq_ids:
                retrieved_faq_ids.append(faq_id)
        for candidate in segment_matches:
            if candidate not in flattened_matches:
                flattened_matches.append(candidate)
        for source in segment_trace.get("live_data_sources", []):
            if source not in live_data_sources:
                live_data_sources.append(source)
        for pair in segment_trace.get("conflicts", []):
            if pair not in conflict_pairs:
                conflict_pairs.append(pair)
        confidence_scores.append(
            float(segment_trace.get("confidence") or 0)
        )

        answer_text = _redact_support_answer(answer, 4000)
        detail = {
            "text": redacted_segment,
            "resolved_intents": [
                {
                    "id": candidate["id"],
                    "title": candidate.get("title") or candidate.get("question", ""),
                    "question": candidate.get("question", ""),
                    "score": candidate.get("score", 0),
                    "action_type": candidate.get("action_type", "answer_only"),
                }
                for candidate in segment_matches
                if candidate.get("id") in segment_resolved_ids
            ],
            "candidate_matches": segment_matches,
            "unresolved": unresolved,
            "reason": reason or (
                "answered_with_live_data"
                if segment_trace.get("live_data_sources")
                else "answered_by_existing_support_flow"
            ),
            "answer_returned": answer_text,
            "live_data_sources": list(segment_trace.get("live_data_sources", [])),
            "conflicts": list(segment_trace.get("conflicts", [])),
            "needs_clarification": is_ambiguous,
            "context_used": context_used,
            "context_segments": [
                redact_support_text(context_segment)
                for context_segment in context_segments
            ],
        }
        segment_details.append(detail)
        prior_detail_by_key[segment_key] = detail
        previous_message_segments.append(segment)
        has_escalated = has_escalated or bool(segment_trace.get("escalated"))

        if is_unknown:
            answer_parts.append(
                (
                    "",
                    "I couldn’t confirm this part yet: "
                    f"“{redacted_segment}”. I’ve noted it for our support team. "
                    "Would you like customer care to help?",
                )
            )
            replies = list(replies) + [_HUMAN_REPLY]
        elif answer_text:
            answer_key = normalized_text(answer_text)
            new_faq_ids = {
                faq_id for faq_id in segment_resolved_ids
                if faq_id not in seen_faq_ids
            }
            if answer_key and answer_key not in seen_answers and (
                not segment_resolved_ids or new_faq_ids
            ):
                title = ""
                if len(segment_resolved_ids) == 1:
                    title = next(
                        (
                            str(candidate.get("title") or candidate.get("question") or "")
                            for candidate in segment_matches
                            if candidate.get("id") == segment_resolved_ids[0]
                        ),
                        "",
                    )
                if not title and segment_trace.get("live_data_sources"):
                    topic_labels = {
                        "delivery": "Delivery",
                        "payments": "Payment",
                        "orders": "Order",
                        "products": "Products",
                        "returns": "Returns",
                    }
                    resolved_topic = segment_trace.get("topic")
                    title = topic_labels.get(
                        resolved_topic if isinstance(resolved_topic, str) else "",
                        "Additional information",
                    )
                answer_parts.append((title, answer_text))
                seen_answers.add(answer_key)
                seen_faq_ids.update(segment_resolved_ids)

        for reply in replies:
            signature = (
                reply.get("action", ""),
                reply.get("message", ""),
                reply.get("selected_faq_id"),
                reply.get("label", ""),
            )
            if signature not in {
                (
                    item.get("action", ""),
                    item.get("message", ""),
                    item.get("selected_faq_id"),
                    item.get("label", ""),
                )
                for item in quick_replies
            }:
                quick_replies.append(reply)

    if not answer_parts:
        return None

    formatted_parts = []
    for title, answer in answer_parts:
        formatted_parts.append(f"{title}:\n{answer}" if title else answer)
    composed_answer = "\n\n".join(formatted_parts)
    if parent_trace is not None:
        parent_trace["detected_intent"] = "multi_intent"
        parent_trace["segments"] = {
            "original_message": redact_support_text(original_message),
            "items": segment_details,
        }
        parent_trace["matches"] = flattened_matches[:40]
        parent_trace["retrieved_faq_ids"] = retrieved_faq_ids[:10]
        parent_trace["confidence"] = max(confidence_scores, default=0.0)
        parent_trace["conflicts"] = conflict_pairs[:10]
        parent_trace["resolved_faq_id"] = (
            retrieved_faq_ids[0] if len(retrieved_faq_ids) == 1 else None
        )
        parent_trace["live_data_sources"] = live_data_sources[:10]
        parent_trace["fallback_reason"] = (
            "partial_unknown_question"
            if any(item["reason"] == "unknown_question" for item in segment_details)
            and unresolved_count < processed_count
            else "unknown_question"
            if any(item["reason"] == "unknown_question" for item in segment_details)
            else "ambiguous_knowledge"
            if any(item["reason"] == "ambiguous_knowledge" for item in segment_details)
            else "conflicting_approved_knowledge"
            if any(
                item["reason"] == "conflicting_approved_knowledge"
                for item in segment_details
            )
            else ""
        )
        parent_trace["response_source"] = (
            "approved_knowledge"
            if has_approved_match
            else "live_data"
            if live_data_sources
            else "fallback"
        )
        parent_trace["escalated"] = has_escalated
    return composed_answer, quick_replies[:10]


def answer_support_question(
    topic: str,
    question: str,
    *,
    conversation: SupportConversation | None = None,
    current_message_id: int | None = None,
    selected_faq_id: int | None = None,
) -> tuple[str, list[dict]]:
    started_at = time.perf_counter()
    trace: dict[str, Any] = {
        "topic": topic if topic in {
            "general", "orders", "payments", "delivery", "returns", "products"
        } else "general",
        "detected_intent": "general",
        "language": detect_language(question),
        "confidence": 0.0,
        "retrieved_faq_ids": [],
        "live_data_sources": [],
        "response_source": "template",
        "fallback_reason": "",
        "resolved_faq_id": None,
        "escalated": False,
    }
    token = _ACTIVE_TRACE.set(trace)
    try:
        answer = _answer_support_question(
            topic,
            question,
            conversation=conversation,
            current_message_id=current_message_id,
            selected_faq_id=selected_faq_id,
        )
        if not _is_broad_help_request(question):
            answer = (
                answer[0],
                [reply for reply in answer[1] if reply not in _TOPIC_REPLIES],
            )
        if conversation:
            customer_name = support_conversation_customer_name(conversation)
            if customer_name:
                answer = (
                    personalize_support_greeting(answer[0], customer_name),
                    answer[1],
                )
    except Exception:
        trace["response_source"] = "fallback"
        trace["fallback_reason"] = "response_error"
        raise
    finally:
        _ACTIVE_TRACE.reset(token)
    trace["latency_ms"] = max(0, round((time.perf_counter() - started_at) * 1000))
    if has_request_context():
        g.support_bot_trace = trace
    return answer


def update_unknown_question_status(
    unknown: SupportBotUnknownQuestion,
    *,
    admin_id: int,
    reviewed: bool,
) -> None:
    unknown.status = "reviewed" if reviewed else "new"
    unknown.reviewed_at = datetime.utcnow() if reviewed else None
    unknown.reviewed_by_admin_id = admin_id if reviewed else None
