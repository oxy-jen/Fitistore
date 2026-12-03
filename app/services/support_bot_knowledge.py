from __future__ import annotations

import hashlib
import re
from datetime import datetime

from flask import url_for
from sqlalchemy.orm import selectinload

from app.extensions import db
from app.models import (
    Product,
    ShopSettings,
    SupportBotFAQ,
    SupportBotUnknownQuestion,
    SupportConversation,
    SupportMessage,
)
from app.services.formatting import money
from app.services.product_images import product_display_image, product_image_url
from app.services.support_chat import support_order_detail_prompt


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
    "available", "availability", "buy", "cheapest", "colour", "colours",
    "color", "colors", "cost", "discount", "discounts", "expensive",
    "image", "images", "in stock", "new arrival", "new arrivals", "photo",
    "photos", "picture", "pictures", "price", "prices", "product",
    "products", "recommend", "recommendation", "restock", "size", "sizes",
    "stock", "variant", "variants", "black", "white", "red", "blue", "ones",
    "more than one",
}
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
    "has my payment failed",
}
_DELIVERY_TERMS = {
    "collect", "collection", "deliver", "delivery", "shipping",
}
_HUMAN_TERMS = (
    "administrator", "customer care", "human", "live agent", "real person",
    "speak to someone", "talk to someone", "talk to a person", "talk to a human",
    "talk to an agent",
)
_HUMAN_REPLY = {"label": "Connect me to customer care", "action": "escalate"}
_TOPIC_REPLIES = (
    {"label": "Products", "message": "I have a product question", "action": "reply"},
    {"label": "Orders", "message": "I need help with an order", "action": "reply"},
    {"label": "Payments", "message": "I have a payment question", "action": "reply"},
    {"label": "Delivery", "message": "I have a delivery question", "action": "reply"},
    _HUMAN_REPLY,
)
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


def _normalize(value: str) -> str:
    return _TOKEN_RE.sub(" ", (value or "").casefold()).strip()


def _contains_phrase(text: str, phrase: str) -> bool:
    normalized_phrase = _normalize(phrase)
    return bool(normalized_phrase and f" {normalized_phrase} " in f" {text} ")


def _has_any(text: str, phrases) -> bool:
    return any(_contains_phrase(text, phrase) for phrase in phrases)


def _topic_for_question(topic: str, text: str) -> str:
    if _has_any(
        text,
        ("payment", "paid", "mpesa", "m pesa", "pay", "transaction", "cash"),
    ):
        return "payments"
    if _has_any(text, _DELIVERY_TERMS):
        return "delivery"
    if _has_any(text, ("return", "refund", "exchange", "wrong product", "damaged")):
        return "returns"
    if _has_any(
        text,
        (
            "order", "tracking", "track", "checkout", "cart", "cancel",
            "cancellation", "change my order", "order number", "order status",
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


def _context_product(
    conversation: SupportConversation | None,
    products: list[Product],
    current_message_id: int | None,
) -> Product | None:
    if not conversation:
        return None
    history = SupportMessage.query.filter_by(
        conversation_id=conversation.id
    ).order_by(SupportMessage.id.desc())
    if current_message_id is not None:
        history = history.filter(SupportMessage.id < current_message_id)
    for previous in history.limit(12).all():
        text = _normalize(previous.body)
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


def _faq_score(question: str, faq: SupportBotFAQ) -> float:
    query = _normalize(question)
    phrases = [faq.question, *(faq.variations or "").splitlines()]
    best = 0.0
    query_tokens = set(query.split())
    for phrase in phrases:
        normalized = _normalize(phrase)
        if not normalized:
            continue
        if normalized == query:
            return 1.0
        if len(normalized) >= 5 and _contains_phrase(query, normalized):
            best = max(best, 0.92)
            continue
        tokens = set(normalized.split())
        if len(tokens) >= 2:
            overlap = len(tokens & query_tokens) / len(tokens)
            best = max(best, overlap * 0.78)
    keywords = [
        _normalize(value)
        for value in re.split(r"[,;\n]+", faq.keywords or "")
        if _normalize(value)
    ]
    if keywords:
        matched = sum(
            1 for keyword in keywords
            if _contains_phrase(query, keyword)
        )
        best = max(best, min(0.82, matched / len(keywords) * 0.82))
    return best


def _matched_faq(topic: str, question: str) -> SupportBotFAQ | None:
    faqs = SupportBotFAQ.query.filter_by(active=True).all()
    scored = [
        (_faq_score(question, faq), faq)
        for faq in faqs
        if faq.topic in {topic, "general"}
    ]
    scored.sort(key=lambda result: (result[0], result[1].id), reverse=True)
    return scored[0][1] if scored and scored[0][0] >= 0.72 else None


def _record_unknown(question: str, conversation: SupportConversation | None) -> None:
    safe_question = _PII_EMAIL_RE.sub("[email]", question)
    safe_question = _PII_ORDER_RE.sub("[order reference]", safe_question)
    safe_question = _PII_TRACKING_RE.sub("[tracking code]", safe_question)
    safe_question = _PII_SECRET_RE.sub("[private code]", safe_question)
    safe_question = _PII_PHONE_RE.sub("[phone]", safe_question)
    safe_question = " ".join(safe_question.split())[:1000]
    normalized = _normalize(safe_question)
    if len(normalized) < 3 or normalized == "shared an attachment":
        return
    question_hash = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    now = datetime.utcnow()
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
    context_product = _context_product(conversation, all_products, current_message_id)
    context_followup = (
        context_product
        if not direct_matches
        and _has_any(
            normalized,
            (
                "this", "these", "it", "those", "other", "more", "ones",
                "black", "white", "red", "blue", "pink", "brown", "green",
                "xs", "small", "medium", "large", "xl", "size", "more than one",
                "other colours", "other colors", "more pictures",
            ),
        )
        else None
    )
    if not product and context_followup:
        product = context_followup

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
    if _has_any(normalized, ("what products", "products do you sell", "product catalogue", "all products")):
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
        if _has_any(normalized, ("restock", "back in stock", "when will")):
            return (
                f"I don’t have a confirmed restock date recorded for {product.name}. "
                "I can connect you with customer care to check.",
                [_HUMAN_REPLY],
            )
        if _has_any(normalized, ("colour", "colours", "color", "colors", "size", "sizes", "black", "white", "red", "blue")):
            return (
                _variant_details(product, normalized, currency)
                + f"\nProduct page: {url_for('public.product_detail', slug=product.slug)}",
                list(_TOPIC_REPLIES),
            )
        return (
            _product_line(
                product,
                currency,
                include_image=_has_any(normalized, ("picture", "pictures", "photo", "photos", "image", "images")),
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
            include_image = _has_any(normalized, ("picture", "pictures", "photo", "photos", "image", "images"))
            return (
                _bounded_list(
                    "Matching products from the current catalogue:",
                    candidates,
                    settings.currency if settings else "KSh",
                    include_image=include_image,
                ),
                list(_TOPIC_REPLIES) + list(_RELATED_PRODUCT_REPLIES),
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
    faq = _matched_faq("payments", question)
    if faq:
        return faq.answer.strip(), list(_TOPIC_REPLIES)
    settings = _current_store_settings()
    instructions = (settings.payment_instructions or "").strip() if settings else ""
    if instructions:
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
        faq = _matched_faq("delivery", question)
        if faq:
            return faq.answer.strip(), list(_TOPIC_REPLIES)
        return (
            "I don’t have a confirmed delivery timeline for your address recorded in the "
            "store settings. Please ask customer care to confirm before placing the order.",
            [_HUMAN_REPLY],
        )
    if _has_any(normalized, ("will the delivery person call", "will they call", "call me before delivery")):
        faq = _matched_faq("delivery", question)
        if faq:
            return faq.answer.strip(), list(_TOPIC_REPLIES)
        return (
            "The store settings don’t specify whether the delivery person will call. "
            "Please confirm this with customer care before the delivery.",
            [_HUMAN_REPLY],
        )
    details = []
    if settings.delivery_area:
        details.append("Delivery area: " + settings.delivery_area.strip())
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
    return "\n".join(details), list(_TOPIC_REPLIES)


def _account_answer(question: str):
    normalized = _normalize(question)
    if _has_any(normalized, ("forgot password", "reset password", "change password")):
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
    if _has_any(normalized, ("previous orders", "order history", "my orders", "change phone", "change email", "delivery address", "update my email", "update my phone")):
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
    if _has_any(normalized, ("hello", "hi", "hey", "good morning", "good afternoon")):
        return (
            "Hi! I can help with products, orders, payments or delivery. What would "
            "you like to know?",
            list(_TOPIC_REPLIES),
        )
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
    if topic == "returns" or _has_any(normalized, ("return", "refund", "exchange", "wrong product", "damaged")):
        if _has_any(normalized, ("return", "refund", "exchange", "wrong product", "damaged")):
            return (
                "Please follow the current FityStores Returns and Refunds policy: "
                + url_for("public.returns_policy")
                + ". If you share your order details, customer care can review your case.",
                [_HUMAN_REPLY],
            )
    if topic == "general" and _has_any(
        normalized,
        ("contact", "located", "location", "where are you", "open today", "opening hours", "physical shop", "genuine", "authentic", "phone number", "whatsapp", "email address"),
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


def answer_support_question(
    topic: str,
    question: str,
    *,
    conversation: SupportConversation | None = None,
    current_message_id: int | None = None,
) -> tuple[str, list[dict]]:
    normalized = _normalize(question)
    if not normalized:
        return "Tell me what you would like help with.", list(_TOPIC_REPLIES)
    if _has_any(normalized, _HUMAN_TERMS):
        return (
            "I’ll connect you with customer care so a person can help.",
            [_HUMAN_REPLY],
        )

    resolved_topic = _topic_for_question(topic, normalized)
    order_status_question = (
        resolved_topic == "orders"
        and _has_any(normalized, _ORDER_STATUS_TERMS)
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

    if resolved_topic == "products":
        product_answer = _product_answer(
            resolved_topic,
            question,
            conversation,
            current_message_id,
        )
        if product_answer:
            return product_answer
        faq = _matched_faq("products", question)
        if faq:
            return faq.answer.strip(), list(_TOPIC_REPLIES)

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
        faq = _matched_faq(resolved_topic, question)
        if faq:
            return faq.answer.strip(), list(_TOPIC_REPLIES)

    static_answer = _known_static_answer(resolved_topic, question)
    if static_answer:
        return static_answer

    _record_unknown(question, conversation)
    return (
        "I don’t have a reliable answer for that yet, so I won’t guess. You can "
        "connect with customer care or choose another topic.",
        list(_TOPIC_REPLIES),
    )


def update_unknown_question_status(
    unknown: SupportBotUnknownQuestion,
    *,
    admin_id: int,
    reviewed: bool,
) -> None:
    unknown.status = "reviewed" if reviewed else "new"
    unknown.reviewed_at = datetime.utcnow() if reviewed else None
    unknown.reviewed_by_admin_id = admin_id if reviewed else None
