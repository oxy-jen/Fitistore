from __future__ import annotations

import re

from app.extensions import db
from app.models import (
    SupportBotFAQ,
    SupportBotFAQVariation,
    SupportBotKnowledgeAudit,
)
from app.services.support_bot_engine import normalized_text


def faq_question_variations(question: str, variations: str = "") -> list[dict[str, object]]:
    candidates = [(question, True)]
    candidates.extend(
        (value.strip(), False)
        for value in re.split(r"[\r\n;]+", variations or "")
        if value.strip()
    )
    unique: dict[str, dict[str, object]] = {}
    for text, is_primary in candidates:
        normalized = normalized_text(text)
        if normalized:
            unique.setdefault(
                normalized,
                {
                    "question": text.strip(),
                    "normalized_question": normalized[:1000],
                    "is_primary": is_primary,
                },
            )
    return list(unique.values())


def find_active_variation_conflicts(
    question: str,
    variations: str,
    *,
    exclude_faq_id: int | None = None,
) -> list[dict[str, object]]:
    candidate_questions = {
        item["normalized_question"]: item["question"]
        for item in faq_question_variations(question, variations)
    }
    if not candidate_questions:
        return []

    active_faqs = SupportBotFAQ.query.filter(
        SupportBotFAQ.active.is_(True),
        SupportBotFAQ.status == "active",
    )
    if exclude_faq_id is not None:
        active_faqs = active_faqs.filter(SupportBotFAQ.id != exclude_faq_id)

    active_entries = active_faqs.all()
    active_faq_ids = [faq.id for faq in active_entries]
    canonical_variations: dict[int, list[str]] = {}
    if active_faq_ids:
        for variation in SupportBotFAQVariation.query.filter(
            SupportBotFAQVariation.faq_id.in_(active_faq_ids),
            SupportBotFAQVariation.status == "active",
        ).all():
            canonical_variations.setdefault(variation.faq_id, []).append(
                variation.question
            )

    conflicts = []
    for faq in active_entries:
        existing_variations = faq_question_variations(
            faq.question,
            faq.variations,
        )
        existing_variations.extend(
            faq_question_variations(
                "",
                "\n".join(canonical_variations.get(faq.id, [])),
            )
        )
        for variation in existing_variations:
            normalized = variation["normalized_question"]
            if normalized in candidate_questions:
                conflicts.append(
                    {
                        "faq_id": faq.id,
                        "title": faq.title or faq.question,
                        "question": candidate_questions[normalized],
                        "existing_question": variation["question"],
                    }
                )
    return conflicts


def sync_faq_variations(
    faq: SupportBotFAQ,
    *,
    actor_admin_id: int | None,
    source_unknown_question_id: int | None = None,
) -> None:
    desired = {
        item["normalized_question"]: item
        for item in faq_question_variations(faq.question, faq.variations)
    }
    existing = {
        variation.normalized_question: variation
        for variation in SupportBotFAQVariation.query.filter_by(faq_id=faq.id).all()
    }
    variation_status = faq.status if faq.status in {"draft", "active", "archived"} else "draft"

    for normalized, item in desired.items():
        variation = existing.pop(normalized, None)
        if variation is None:
            variation = SupportBotFAQVariation(
                faq_id=faq.id,
                normalized_question=normalized,
                question=str(item["question"]),
                is_primary=bool(item["is_primary"]),
                created_by_admin_id=actor_admin_id,
                source_unknown_question_id=source_unknown_question_id,
            )
            db.session.add(variation)
        else:
            variation.question = str(item["question"])
            variation.is_primary = bool(item["is_primary"])
            variation.updated_by_admin_id = actor_admin_id
            variation.source_unknown_question_id = (
                source_unknown_question_id or variation.source_unknown_question_id
            )
        variation.status = variation_status

    for stale_variation in existing.values():
        stale_variation.status = "archived"
        stale_variation.updated_by_admin_id = actor_admin_id


def add_knowledge_audit(
    event_type: str,
    *,
    actor_admin_id: int | None,
    faq_id: int | None = None,
    variation_id: int | None = None,
    unknown_question_id: int | None = None,
    reason: str = "",
    details: dict | None = None,
) -> None:
    db.session.add(
        SupportBotKnowledgeAudit(
            event_type=event_type[:48],
            actor_admin_id=actor_admin_id,
            faq_id=faq_id,
            variation_id=variation_id,
            unknown_question_id=unknown_question_id,
            reason=reason[:1000],
            details=details or {},
        )
    )
