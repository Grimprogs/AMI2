# -*- coding: utf-8 -*-
from typing import List, Dict, Any

_GENDER_KEYWORDS = ["gender", "लिंग"]
_AADHAR_KEYWORDS = ["upload adhar", "upload aadhar", "upload aadhaar", "आधार अपलोड"]
_PHOTO_KEYWORDS  = ["upload respondent's image", "upload respondent image",
                    "respondent photo", "फोटो अपलोड"]


def _is_skipped_question(question_key: str) -> bool:
    """
    Returns True for questions auto-passed upstream:
    gender (voice-detected), aadhar upload, photo upload.
    These are excluded from all deficiency lists.
    """
    k = question_key.lower()
    return (
        any(kw in k for kw in _GENDER_KEYWORDS)
        or any(kw in k for kw in _AADHAR_KEYWORDS)
        or any(kw in k for kw in _PHOTO_KEYWORDS)
    )


def analyze_coverage(coverage: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Compute summary statistics from question coverage results.
    Feeds into Stage 3 Parameter 1 (Question Skipping) scoring.

    Gender, aadhar upload, and photo upload questions are always auto-passed
    upstream (gemini_mapper.py) so they count correctly in asked/answered/matched
    totals. They are explicitly excluded from skipped_list, prompted_list, and
    mismatched_list so they never appear as deficiencies.
    """
    total    = len(coverage)
    asked    = sum(1 for q in coverage if q.get("was_asked"))
    answered = sum(1 for q in coverage if q.get("was_answered"))
    matches  = sum(1 for q in coverage if q.get("answer_matches"))
    prompted = sum(1 for q in coverage if q.get("answer_prompted"))
    rushed   = sum(1 for q in coverage if q.get("surveyor_rushed"))
    skipped  = total - asked

    # Gender, aadhar upload, and photo upload are excluded from all deficiency lists
    skipped_questions = [
        q["question_key"] for q in coverage
        if not q.get("was_asked") and not _is_skipped_question(q["question_key"])
    ]
    prompted_questions = [
        q["question_key"] for q in coverage
        if q.get("answer_prompted") and not _is_skipped_question(q["question_key"])
    ]
    mismatched_questions = [
        q["question_key"] for q in coverage
        if q.get("was_answered") and not q.get("answer_matches")
        and not _is_skipped_question(q["question_key"])
    ]

    return {
        "total_questions":    total,
        "questions_asked":    asked,
        "questions_answered": answered,
        "questions_matched":  matches,
        "questions_skipped":  skipped,
        "questions_prompted": prompted,
        "questions_rushed":   rushed,
        "skipped_list":       skipped_questions,
        "prompted_list":      prompted_questions,
        "mismatched_list":    mismatched_questions,
        "coverage_percent":   round((asked / total * 100) if total > 0 else 0, 1),
        "match_percent":      round((matches / answered * 100) if answered > 0 else 0, 1)
    }