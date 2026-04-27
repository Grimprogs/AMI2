# -*- coding: utf-8 -*-
import vertexai
from vertexai.generative_models import GenerativeModel
import json
import time
from typing import List, Dict, Any

from variation_scorer import compute_variation_parameter
from forced_scorer    import compute_forced_parameter


def format_transcript(transcript: List[Dict[str, Any]]) -> str:
    lines = []
    for utt in transcript:
        speaker = utt.get("speaker", "UNKNOWN")
        text    = utt.get("text", "")
        start   = utt.get("start_sec", 0)
        lines.append(f"[{start:.1f}s] {speaker}: {text}")
    return "\n".join(lines)


def format_coverage_detail(coverage_raw: List[Dict[str, Any]]) -> str:
    lines = []
    for q in coverage_raw:
        status = []
        if not q.get("was_asked"):
            status.append("NOT ASKED")
        if not q.get("was_answered"):
            status.append("NOT ANSWERED")
        if q.get("was_answered") and not q.get("answer_matches"):
            status.append("ANSWER MISMATCH")
        if q.get("answer_prompted"):
            status.append("ANSWER PROMPTED")
        if q.get("surveyor_rushed"):
            status.append("RUSHED")
        status_str = ", ".join(status) if status else "OK"
        lines.append(
            f"  Q: {q['question_key']} | Expected: {q['expected_answer']} "
            f"| Status: {status_str} | Evidence: {q.get('evidence', '')}"
        )
    return "\n".join(lines)


def score_interview(
    transcript:       List[Dict[str, Any]],
    coverage_raw:     List[Dict[str, Any]],
    coverage_summary: Dict[str, Any],
    metadata:         Dict[str, Any],
    fake_detection:   Dict[str, Any],
    audioanswers:     List,
    gcp_project:      str,
    gcp_location:     str = "us-central1",
    part:             str = "survey",
    retries:          int = 3
) -> Dict[str, Any]:
    """
    Score an interview using Gemini on Vertex AI.

    Authentication uses Application Default Credentials (ADC).

    Args:
        transcript:       Diarized transcript utterances.
        coverage_raw:     Per-question mapping results from map_questions().
        coverage_summary: Aggregated coverage stats.
        metadata:         Interview metadata dict.
        fake_detection:   Fake-detection signals from Stage 2.
        audioanswers:     Raw audioanswers list (for variation scoring).
        gcp_project:      GCP project ID (replaces the old api_key parameter).
        gcp_location:     Vertex AI region (default: us-central1).
        part:             "survey" or "registration".
        retries:          Number of retry attempts on failure.
    """
    from scoring_prompt import SCORING_PROMPT_REGISTRATION, SCORING_PROMPT_SURVEY

    PROMPT_TEMPLATE = (
        SCORING_PROMPT_REGISTRATION
        if part == "registration"
        else SCORING_PROMPT_SURVEY
    )

    vertexai.init(project=gcp_project, location=gcp_location)
    model = GenerativeModel("gemini-2.5-flash")

    prompt = PROMPT_TEMPLATE.format(
        metadata         = json.dumps(metadata, indent=2),
        coverage_summary = json.dumps(coverage_summary, indent=2),
        coverage_detail  = format_coverage_detail(coverage_raw),
        transcript_text  = format_transcript(transcript)
    )

    for attempt in range(retries):
        try:
            response = model.generate_content(prompt)

            raw = response.text.strip()
            if raw.startswith("```"):
                raw = raw.split("```")[1]
                if raw.startswith("json"):
                    raw = raw[4:]
            raw = raw.strip()

            result = json.loads(raw)

            # -- Enforce special rules server-side ---------------------------
            interview_type = result.get("interview_type", "genuine")

            if interview_type == "fake":
                result["total_score"] = 0
                for p in result.get("parameters", []):
                    p["score"]  = 0
                    p["points"] = 0.0
                # Fake interviews skip penalty parameters — return early
                result.pop("forced_indicators", None)
                result.setdefault("fake_indicators", [])
                if fake_detection.get("is_fake"):
                    result["fake_indicators"].extend(fake_detection["indicators"])
                return result

            # Genuine (or legacy "forced" from prompt — treated as genuine below)
            # Normalise any legacy forced type returned by Gemini to genuine,
            # since forced behaviour is now handled by Parameter 10.
            if interview_type == "forced":
                result["interview_type"] = "genuine"
                interview_type = "genuine"

            computed = sum(p.get("points", 0) for p in result.get("parameters", []))
            result["total_score"] = round(computed, 1)

            # -- Merge in fake detection from Stage 2 ------------------------
            result.setdefault("fake_indicators", [])
            if fake_detection.get("is_fake"):
                result["fake_indicators"].extend(fake_detection["indicators"])

            # -- Remove old forced_indicators --------------------------------
            result.pop("forced_indicators", None)

            # -- Append Parameter 9: Variation -------------------------------
            existing_count = len(result.get("parameters", []))
            variation_param = compute_variation_parameter(
                audioanswers = audioanswers,
                coverage_raw = coverage_raw,
                transcript   = transcript,
                model        = model,
                parameter_id = existing_count + 1
            )
            result["parameters"].append(variation_param)

            # -- Append Parameter 10: Forced ---------------------------------
            forced_param = compute_forced_parameter(
                coverage_summary = coverage_summary,
                transcript       = transcript,
                parameter_id     = existing_count + 2
            )
            result["parameters"].append(forced_param)

            # -- Recompute total_score with penalties ------------------------
            # Only one penalty parameter can apply at a time (max -25).
            # If both trigger, the variation penalty takes precedence and
            # the forced parameter is zeroed out (but still logged).
            variation_triggered = variation_param["points"] < 0
            forced_triggered    = forced_param["points"] < 0

            if variation_triggered and forced_triggered:
                # Suppress forced penalty — variation already covers it
                forced_param["points"] = 0.0
                forced_param["justification"] = (
                    "[Penalty waived — Answer Variation penalty already applied.] "
                    + forced_param["justification"]
                )

            penalty = variation_param["points"] + forced_param["points"]
            result["total_score"] = round(max(0.0, result["total_score"] + penalty), 1)

            return result

        except Exception as e:
            print(f"[Stage3] Attempt {attempt + 1} failed ({part}): {e}")
            if attempt < retries - 1:
                time.sleep(5 * (attempt + 1))
            else:
                return {
                    "interview_type":  "genuine",
                    "total_score":     -1,
                    "parameters":      [],
                    "fake_indicators": [],
                    "overall_notes":   f"Scoring failed after {retries} attempts — manual review required. Error: {str(e)}"
                }