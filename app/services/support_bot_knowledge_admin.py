from __future__ import annotations

import re
from difflib import SequenceMatcher

from app.extensions import db
from app.models import (
    SupportBotFAQ,
    SupportBotFAQVariation,
    SupportBotKnowledgeAudit,
    SupportBotUnknownQuestion,
)
from sqlalchemy.orm import selectinload

from app.services.support_bot_engine import (
    _lexical_score,
    _match_evidence,
    normalized_text,
)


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


def preview_support_knowledge_matches(
    question: str,
    *,
    variations: str = "",
    keywords: str = "",
    answer: str = "",
    exclude_faq_id: int | None = None,
    exclude_unknown_id: int | None = None,
) -> dict[str, list[dict]]:
    candidate_questions = faq_question_variations(question, variations)
    if not candidate_questions:
        return {"faq_matches": [], "unanswered_matches": []}

    candidate_texts = [
        item["question"]
        for item in candidate_questions
        if item["question"]
    ]
    candidate_normalized = {
        item["normalized_question"]
        for item in candidate_questions
        if item["normalized_question"]
    }
    candidate_keywords = [
        value.strip()
        for value in re.split(r"[,;\n]+", keywords or "")
        if normalized_text(value)
    ]
    candidate_answer = normalized_text(answer)
    faqs = SupportBotFAQ.query.options(
        selectinload(SupportBotFAQ.canonical_question_variations)
    ).order_by(SupportBotFAQ.id.desc()).all()
    faq_matches = []

    for faq in faqs:
        if faq.id == exclude_faq_id:
            continue
        faq_variations = [
            value.strip()
            for value in re.split(r"[\r\n;]+", faq.variations or "")
            if value.strip()
        ]
        faq_variations.extend(
            variation.question
            for variation in faq.canonical_question_variations
            if variation.status != "archived"
        )
        faq_variations = list(dict.fromkeys(faq_variations))
        faq_keywords = [
            value.strip()
            for value in re.split(r"[,;\n]+", faq.keywords or "")
            if value.strip()
        ]
        entry = {
            "question": faq.question,
            "variations": tuple(faq_variations),
            "keywords": tuple(faq_keywords),
        }
        best_score = 0.0
        best_method = "keyword"
        best_query = candidate_texts[0]
        for candidate in candidate_texts:
            score, method = _lexical_score(candidate, entry)
            if score > best_score:
                best_score = score
                best_method = method
                best_query = candidate

        faq_question_norms = {
            normalized_text(value)
            for value in (faq.question, *faq_variations)
            if normalized_text(value)
        }
        exact_duplicate = bool(candidate_normalized & faq_question_norms)
        matched_phrase, matched_keywords, explanation = _match_evidence(
            best_query,
            entry,
            best_method,
        )
        searchable_terms = [
            *faq_question_norms,
            *(normalized_text(value) for value in faq_keywords),
        ]
        matched_input_keywords = [
            keyword
            for keyword in candidate_keywords
            if any(
                normalized_text(keyword) == term
                or f" {normalized_text(keyword)} " in f" {term} "
                for term in searchable_terms
                if term
            )
        ]

        faq_answer = faq.answer or ""
        faq_answer_norm = normalized_text(faq_answer)
        answer_similarity = (
            SequenceMatcher(None, candidate_answer, faq_answer_norm).ratio()
            if candidate_answer and faq_answer_norm
            else 0.0
        )
        similar_answer = bool(
            candidate_answer
            and faq_answer_norm
            and (
                candidate_answer == faq_answer_norm
                or (
                    min(len(candidate_answer), len(faq_answer_norm)) >= 24
                    and answer_similarity >= 0.88
                )
            )
        )
        answer_differs = bool(
            candidate_answer
            and faq_answer_norm
            and candidate_answer != faq_answer_norm
        )
        potential_conflict = bool(
            answer_differs
            and (exact_duplicate or best_score >= 0.58)
        )
        signals = []
        if exact_duplicate:
            signals.append("Exact question or variation")
        elif best_score >= 0.3:
            signals.append("Similar question")
        if matched_keywords or matched_input_keywords:
            signals.append("Keyword overlap")
        if similar_answer:
            signals.append("Similar answer")
        if potential_conflict:
            signals.append("Review for a different answer")
        if not signals:
            continue

        faq_matches.append({
            "id": faq.id,
            "title": faq.title or faq.question,
            "question": faq.question,
            "answer": faq_answer,
            "topic": faq.topic,
            "status": faq.status,
            "is_active": bool(faq.active and faq.status == "active"),
            "score": round(best_score, 3),
            "match_method": best_method,
            "matched_phrase": matched_phrase,
            "matched_keywords": list(matched_keywords),
            "matched_input_keywords": matched_input_keywords,
            "signals": signals,
            "exact_duplicate": exact_duplicate,
            "potential_conflict": potential_conflict,
            "match_explanation": explanation,
        })

    faq_matches.sort(
        key=lambda item: (
            not item["exact_duplicate"],
            not item["potential_conflict"],
            -item["score"],
            not item["is_active"],
            item["question"].casefold(),
        )
    )

    unanswered_matches = []
    unanswered_questions = SupportBotUnknownQuestion.query.filter(
        SupportBotUnknownQuestion.merged_into_id.is_(None)
    ).order_by(
        SupportBotUnknownQuestion.last_seen_at.desc(),
        SupportBotUnknownQuestion.id.desc(),
    ).all()
    for unknown in unanswered_questions:
        if unknown.id == exclude_unknown_id:
            continue
        entry = {
            "question": unknown.question,
            "variations": (),
            "keywords": (),
        }
        best_score = 0.0
        best_method = "keyword"
        for candidate in candidate_texts:
            score, method = _lexical_score(candidate, entry)
            if score > best_score:
                best_score = score
                best_method = method
        exact_match = normalized_text(unknown.question) in candidate_normalized
        if not exact_match and best_score < 0.3:
            continue
        unanswered_matches.append({
            "id": unknown.id,
            "question": unknown.question,
            "occurrences": unknown.occurrences,
            "status": unknown.status,
            "score": round(best_score, 3),
            "match_method": best_method,
            "exact_match": exact_match,
            "last_seen_at": unknown.last_seen_at.isoformat(),
        })

    unanswered_matches.sort(
        key=lambda item: (
            not item["exact_match"],
            -item["score"],
            item["question"].casefold(),
        )
    )
    return {
        "faq_matches": faq_matches[:8],
        "unanswered_matches": unanswered_matches[:6],
    }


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
