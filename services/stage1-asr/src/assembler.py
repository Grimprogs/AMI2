# -*- coding: utf-8 -*-
import re
from typing import List, Dict, Any, Tuple


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

def assemble_transcript(
    all_utterances: List[List[Dict[str, Any]]],
    overlap_ms: int = 30 * 1000
) -> List[Dict[str, Any]]:
    """
    Merge utterances from all chunks into one clean transcript.
    Handles overlap by deduplicating utterances at chunk boundaries.
    Speaker labels at this point are: SURVEYOR, RESPONDENT_1, RESPONDENT_2, ...
    """
    if not all_utterances:
        return []

    merged = list(all_utterances[0])

    for chunk_idx in range(1, len(all_utterances)):
        current_chunk = all_utterances[chunk_idx]
        if not current_chunk:
            continue

        prev_last_end     = merged[-1]["end_sec"] if merged else 0
        overlap_start_sec = prev_last_end - (overlap_ms / 1000.0)

        for utt in current_chunk:
            if utt["start_sec"] > overlap_start_sec:
                merged.append(utt)

    merged.sort(key=lambda x: x["start_sec"])
    return merged


# ---------------------------------------------------------------------------
# Speaker identification
# ---------------------------------------------------------------------------

def _is_respondent_label(label: str) -> bool:
    return bool(re.match(r"^RESPONDENT_\d+$", label))


def _talk_time(utterances: List[Dict], speaker: str) -> float:
    return sum(
        u["end_sec"] - u["start_sec"]
        for u in utterances
        if u.get("speaker") == speaker
    )


def _question_ratio(utterances: List[Dict], speaker: str) -> float:
    """
    Fraction of this speaker's utterances that end with '?' or contain
    common survey question patterns. Higher = more likely surveyor.
    """
    turns = [u for u in utterances if u.get("speaker") == speaker]
    if not turns:
        return 0.0
    question_turns = sum(
        1 for u in turns
        if u.get("text", "").strip().endswith("?")
        or "का?" in u.get("text", "")
        or "का " in u.get("text", "")
    )
    return question_turns / len(turns)


def identify_speakers(
    transcript: List[Dict[str, Any]]
) -> Tuple[str, str, Dict[str, float]]:
    """
    From a transcript with SURVEYOR / RESPONDENT_1 / RESPONDENT_2 ... labels,
    identify:
      - surveyor_label  : the label Gemini assigned to the surveyor
      - primary_label   : the label of the primary respondent (most talk time
                          among all non-surveyor speakers)
      - talk_times      : dict of {label: talk_time_sec} for all speakers

    Surveyor identification uses both talk-time ratio and question-asking ratio.
    If Gemini already labelled someone SURVEYOR, that is used directly.
    Otherwise the speaker with the highest combined score is assigned SURVEYOR.

    Returns (surveyor_label, primary_respondent_label, talk_times)
    """
    # Collect all distinct speaker labels (ignore UNKNOWN / ERROR)
    all_labels = set(
        u["speaker"] for u in transcript
        if u.get("speaker") not in ("UNKNOWN", "ERROR")
    )

    talk_times = {label: _talk_time(transcript, label) for label in all_labels}

    # --- Identify surveyor ---------------------------------------------------
    # If Gemini already put a SURVEYOR label, trust it
    if "SURVEYOR" in all_labels:
        surveyor_label = "SURVEYOR"
    else:
        # Score each speaker: 0.5 * normalised_talk_time + 0.5 * question_ratio
        total_time = sum(talk_times.values()) or 1.0
        scores = {}
        for label in all_labels:
            tt_score = talk_times[label] / total_time
            q_score  = _question_ratio(transcript, label)
            scores[label] = 0.5 * tt_score + 0.5 * q_score
        surveyor_label = max(scores, key=scores.__getitem__)

    print(f"[Stage1] Surveyor identified as: {surveyor_label} "
          f"(talk time: {talk_times.get(surveyor_label, 0):.1f}s)")

    # --- Identify primary respondent (most talk time among non-surveyors) ----
    respondent_labels = {
        label: tt for label, tt in talk_times.items()
        if label != surveyor_label
    }

    if not respondent_labels:
        # Edge case: only one speaker detected
        primary_label = surveyor_label
        print("[Stage1] WARNING: Only one speaker detected in transcript")
    else:
        primary_label = max(respondent_labels, key=respondent_labels.__getitem__)
        discarded = {k: v for k, v in respondent_labels.items() if k != primary_label}
        print(f"[Stage1] Primary respondent: {primary_label} "
              f"(talk time: {respondent_labels[primary_label]:.1f}s)")
        if discarded:
            print(f"[Stage1] Discarding secondary speakers: "
                  f"{', '.join(f'{k}({v:.1f}s)' for k, v in discarded.items())}")

    return surveyor_label, primary_label, talk_times


def filter_transcript(
    transcript: List[Dict[str, Any]],
    surveyor_label: str,
    primary_label: str
) -> List[Dict[str, Any]]:
    """
    Keep only utterances from surveyor and primary respondent.
    Remap their labels to the canonical SURVEYOR / RESPONDENT used downstream.
    Discard all other speakers completely.
    """
    keep = {surveyor_label, primary_label}
    label_map = {
        surveyor_label: "SURVEYOR",
        primary_label:  "RESPONDENT"
    }

    filtered = []
    for utt in transcript:
        speaker = utt.get("speaker")
        if speaker in keep:
            new_utt = dict(utt)
            new_utt["speaker"] = label_map[speaker]
            filtered.append(new_utt)
        # else: completely discard

    return filtered


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------

def compute_transcript_stats(utterances: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Compute basic statistics about the final filtered transcript.
    At this point speaker labels are canonical: SURVEYOR / RESPONDENT.
    """
    surveyor_turns   = [u for u in utterances if u["speaker"] == "SURVEYOR"]
    respondent_turns = [u for u in utterances if u["speaker"] == "RESPONDENT"]

    total_duration = max(
        (u["end_sec"] for u in utterances), default=0
    )

    surveyor_talk_time   = sum(u["end_sec"] - u["start_sec"] for u in surveyor_turns)
    respondent_talk_time = sum(u["end_sec"] - u["start_sec"] for u in respondent_turns)

    return {
        "total_duration_sec":        round(total_duration, 2),
        "total_utterances":          len(utterances),
        "surveyor_turns":            len(surveyor_turns),
        "respondent_turns":          len(respondent_turns),
        "surveyor_talk_time_sec":    round(surveyor_talk_time, 2),
        "respondent_talk_time_sec":  round(respondent_talk_time, 2),
        "unknown_turns":             len([u for u in utterances if u["speaker"] == "UNKNOWN"])
    }