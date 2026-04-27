# -*- coding: utf-8 -*-
"""
variation_scorer.py  —  services/stage3-scoring/src/
Computes Parameter 9: Answer Variation (Audio vs Transcript)

Two checks are performed:

CHECK 1 — Answer Mismatch
  Cross-checks audioanswers (surveyor-submitted app value) against what the
  respondent actually said in the transcript (coverage_raw evidence field).
  A meaningful factual mismatch = variation_found = True.

CHECK 2 — Premature Response
  Detects cases where the respondent started speaking before the surveyor
  finished asking the question (or before the question was asked at all).
  Detected purely from transcript timing:
    - RESPONDENT utterance starts before SURVEYOR utterance ends
      (i.e. respondent start_sec < surveyor end_sec for the same Q-A pair), OR
    - RESPONDENT utterance starts within _PREMATURE_GAP seconds of SURVEYOR
      utterance starting — surveyor hadn't had time to finish the question.
  Only flagged when the respondent spoke for >= _MIN_RESP_DURATION seconds
  (filters out filler/acknowledgement sounds).

Rules:
  - Gender, aadhar upload, and photo upload questions are always excluded.
  - Any variation (either check) = points = -25 flat.
  - Uses the same Gemini model instance already configured in gemini_scorer.py.
"""

import json
import re
from typing import List, Dict, Any, Optional

# ---------------------------------------------------------------------------
# Skip keywords — must match gemini_mapper.py / coverage_analyzer.py
# ---------------------------------------------------------------------------
_SKIP_KEYWORDS = [
    "gender", "लिंग",
    "upload adhar", "upload aadhar", "upload aadhaar", "आधार अपलोड",
    "upload respondent's image", "upload respondent image",
    "respondent photo", "फोटो अपलोड",
]


def _is_skipped_question(question_text: str) -> bool:
    t = question_text.lower()
    return any(kw in t for kw in _SKIP_KEYWORDS)


# ---------------------------------------------------------------------------
# Premature response detection constants
# ---------------------------------------------------------------------------
_PREMATURE_GAP      = 2.0   # seconds — respondent starts within this of surveyor START
_MIN_RESP_DURATION  = 0.8   # seconds — ignore very short respondent utterances (fillers)


# ---------------------------------------------------------------------------
# Question key matcher (unchanged from original)
# ---------------------------------------------------------------------------

def _match_question_key(question_text: str, coverage_raw: List[Dict]) -> Optional[str]:
    """Match an audioanswers question string to a coverage_raw question_key."""
    q_lower = question_text.lower()
    for row in coverage_raw:
        key = row["question_key"]
        if key.lower() in q_lower or q_lower in key.lower():
            return key
    q_tokens = set(re.findall(r'\w+', q_lower))
    best_key, best_score = None, 0
    for row in coverage_raw:
        k_tokens = set(re.findall(r'\w+', row["question_key"].lower()))
        overlap  = len(q_tokens & k_tokens)
        if overlap > best_score:
            best_score, best_key = overlap, row["question_key"]
    return best_key if best_score >= 3 else None


# ---------------------------------------------------------------------------
# Check 2: Premature response detection (timing-based, no LLM)
# ---------------------------------------------------------------------------

def detect_premature_responses(transcript: List[Dict]) -> List[Dict]:
    """
    Walk the transcript looking for SURVEYOR → RESPONDENT pairs where the
    respondent started speaking before the surveyor finished asking.

    Returns a list of events:
    {
        "at_sec":          float,   # respondent start time
        "surveyor_text":   str,
        "respondent_text": str,
        "reason":          str      # "overlap" or "too_soon"
    }
    """
    events = []

    for i in range(len(transcript) - 1):
        surv = transcript[i]
        resp = transcript[i + 1]

        if surv.get("speaker") != "SURVEYOR" or resp.get("speaker") != "RESPONDENT":
            continue

        resp_duration = resp.get("end_sec", 0) - resp.get("start_sec", 0)
        if resp_duration < _MIN_RESP_DURATION:
            continue   # too short — filler sound, not a real answer

        surv_start = surv.get("start_sec", 0)
        surv_end   = surv.get("end_sec",   surv_start)
        resp_start = resp.get("start_sec", 0)

        if resp_start < surv_end:
            # Respondent started while surveyor was still speaking — true overlap
            events.append({
                "at_sec":          round(resp_start, 1),
                "surveyor_text":   surv.get("text", ""),
                "respondent_text": resp.get("text", ""),
                "reason":          "overlap — respondent spoke before surveyor finished asking"
            })
        elif resp_start - surv_start < _PREMATURE_GAP:
            # Respondent started within _PREMATURE_GAP of surveyor STARTING —
            # surveyor can't have finished a full question in that time.
            events.append({
                "at_sec":          round(resp_start, 1),
                "surveyor_text":   surv.get("text", ""),
                "respondent_text": resp.get("text", ""),
                "reason":          (
                    f"too soon — respondent answered {resp_start - surv_start:.1f}s "
                    f"after surveyor started (threshold: {_PREMATURE_GAP}s)"
                )
            })

    return events


# ---------------------------------------------------------------------------
# Check 1: Answer mismatch prompt builder
# ---------------------------------------------------------------------------

def _build_variation_prompt(pairs: List[Dict]) -> str:
    lines = []
    for i, p in enumerate(pairs):
        lines.append(
            f"[{i+1}] Question: {p['question_key']}\n"
            f"    Audio Answer (submitted by surveyor in app): {p['audio_answer']}\n"
            f"    Transcript Evidence (what respondent actually said): {p['transcript_evidence']}\n"
        )
    pairs_text = "\n".join(lines)
    return f"""You are auditing a field survey interview. Detect VARIATION — cases where the
answer the surveyor submitted in the app does NOT match what the respondent
actually said in the transcript.

A variation is a meaningful factual mismatch. Examples:
- Audio says "YES" but transcript shows respondent said "NO"
- Audio says "Government Hospital" but respondent said "Private Clinic"
- Audio says "Smartphone" but respondent said "Keypad phone"

NOT a variation:
- Same meaning expressed differently (synonym, translation, short vs full name)
- Minor wording differences with identical meaning
- Questions where transcript evidence is missing or unclear

{pairs_text}

Respond ONLY with valid JSON, no preamble, no markdown fences:
{{
  "results": [
    {{
      "question_key": "<exact question key>",
      "variation_detected": true or false,
      "reason": "<one sentence>"
    }}
  ]
}}"""


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def compute_variation_parameter(
    audioanswers: List,
    coverage_raw: List[Dict],
    transcript:   List[Dict],
    model,
    parameter_id: int = 9
) -> Dict[str, Any]:
    """
    audioanswers : stage2_output["audioanswers"]
    coverage_raw : stage2_output["coverage_raw"]
    transcript   : stage2_output["transcript"]
    model        : genai.GenerativeModel instance (already configured)
    """
    evidence_by_key = {row["question_key"]: row.get("evidence", "") for row in coverage_raw}

    # -- Check 2: Premature responses (timing, no LLM) ----------------------
    premature_events      = detect_premature_responses(transcript)
    premature_found       = len(premature_events) > 0

    # -- Check 1: Answer mismatch (LLM) -------------------------------------
    pairs_to_check = []
    for item in audioanswers:
        audio_answer  = item[0]
        question_text = item[1]

        if _is_skipped_question(question_text):
            continue

        if audio_answer is None or str(audio_answer).strip() in ("", "(no answer recorded)"):
            continue

        matched_key         = _match_question_key(question_text, coverage_raw)
        transcript_evidence = evidence_by_key.get(matched_key or "", "No transcript evidence available.")

        pairs_to_check.append({
            "question_key":        matched_key or question_text[:80],
            "audio_answer":        str(audio_answer).strip(),
            "transcript_evidence": transcript_evidence
        })

    mismatch_results = []
    if pairs_to_check:
        try:
            prompt   = _build_variation_prompt(pairs_to_check)
            response = model.generate_content(prompt)
            raw      = response.text.strip()
            raw      = re.sub(r"```json|```", "", raw).strip()
            parsed   = json.loads(raw)
            mismatch_results = parsed.get("results", [])
        except Exception as e:
            print(f"[Stage3] Variation scoring (mismatch check) failed: {e}")

    mismatched_questions = [r["question_key"] for r in mismatch_results if r.get("variation_detected")]
    mismatch_found       = len(mismatched_questions) > 0

    variation_found = mismatch_found or premature_found

    # -- Build justification ------------------------------------------------
    parts = []

    if mismatch_found:
        details = "; ".join(
            f"{r['question_key']}: {r.get('reason', '')}"
            for r in mismatch_results if r.get("variation_detected")
        )
        parts.append(
            f"Answer mismatch in {len(mismatched_questions)} question(s): {details}"
        )
    elif pairs_to_check:
        parts.append(
            f"No answer mismatch found across {len(pairs_to_check)} verified question(s)"
        )

    if premature_found:
        premature_summary = "; ".join(
            f"[{e['at_sec']}s] {e['reason']}" for e in premature_events
        )
        parts.append(
            f"Premature response detected in {len(premature_events)} instance(s): {premature_summary}"
        )
    else:
        parts.append("No premature responses detected")

    justification = ". ".join(parts)
    if variation_found:
        justification += ". Penalty: -25 points."

    return {
        "parameter_id":           parameter_id,
        "parameter_name":         "Answer Variation (Audio vs Transcript)",
        "score":                  0 if variation_found else 1,
        "points":                 -25.0 if variation_found else 0.0,
        "variation_found":        variation_found,
        "mismatch_found":         mismatch_found,
        "premature_found":        premature_found,
        "mismatched_questions":   mismatched_questions,
        "premature_events":       premature_events,
        "justification":          justification
    }