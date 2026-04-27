# -*- coding: utf-8 -*-
from pydantic import BaseModel, field_validator
from typing import List, Optional
from enum import Enum


class InterviewType(str, Enum):
    GENUINE = "genuine"
    FAKE    = "fake"
    FORCED  = "forced"


class ParameterScore(BaseModel):
    parameter_id:   int
    parameter_name: str
    score:          int
    points:         float
    justification:  str

    @field_validator("score")
    @classmethod
    def score_must_be_valid(cls, v):
        # Parameters 9 and 10 use score 0 or 1; others use 0-5
        if v < 0 or v > 5:
            raise ValueError(f"Score must be 0-5, got {v}")
        return v

    @field_validator("points")
    @classmethod
    def points_must_be_valid(cls, v):
        # Penalty parameters (9, 10) can be -25; regular parameters max 12.5
        if v < -25 or v > 12.5:
            raise ValueError(f"Points must be between -25 and 12.5, got {v}")
        return v


class PartResult(BaseModel):
    """Score for one part (registration or survey)."""
    part:              str
    interview_type:    InterviewType
    final_score:       float
    total_questions:   int
    questions_asked:   int
    questions_skipped: int
    questions_matched: int
    coverage_percent:  float
    match_percent:     float
    mismatched_list:   List[str]
    parameters:        List[ParameterScore]
    fake_indicators:   List[str]
    overall_notes:     str
    needs_review:      bool

    @field_validator("final_score")
    @classmethod
    def score_in_range(cls, v):
        if v < -50 or v > 100:
            raise ValueError(f"Final score out of range: {v}")
        return v


class AuditResult(BaseModel):
    """Combined result for one HSA interview (both parts)."""
    interview_id:   str
    surveyor:       str
    date:           str
    gps_flag:       bool
    gps_note:       str
    part1:          PartResult
    part2:          PartResult
    combined_score: float
    needs_review:   bool


PARAM_NAMES = {
    1: "Question Skipping / Incomplete Recording",
    2: "Questionnaire / Subject Knowledge",
    3: "Voice Clarity / Energy / Enthusiasm",
    4: "Questioning Skills / Probing",
    5: "Convincing Skills",
    6: "Politeness and Courtesy",
    7: "Rate of Speech",
    8: "Professionalism",
    9: "Answer Variation (Audio vs Transcript)",
    10: "Forced / Probing Behaviour"
}


def build_part_result(stage3_output: dict) -> PartResult:
    """Build a PartResult from one Stage 3 scoring output dict."""
    part             = stage3_output.get("part", "survey")
    scoring          = stage3_output.get("scoring", {})
    coverage_summary = stage3_output.get("coverage_summary", {})

    interview_type = scoring.get("interview_type", "genuine")
    final_score    = scoring.get("total_score", -1)

    if interview_type not in ("genuine", "fake", "forced"):
        interview_type = "genuine"

    if interview_type == "fake":
        final_score = 0
    else:
        # Clamp to 0-100; penalties are already applied in Stage 3
        final_score = max(0.0, min(100.0, float(final_score)))

    needs_review = (
        interview_type in ("fake", "forced")
        or final_score < 50
        or final_score == -1
        or coverage_summary.get("coverage_percent", 100) < 60
        or coverage_summary.get("match_percent", 100) < 60
    )

    # Build parameters — fill missing with defaults for params 1-8.
    # Params 9 and 10 are passed through as-is from Stage 3 if present.
    raw_params = scoring.get("parameters", [])
    raw_by_id  = {p["parameter_id"]: p for p in raw_params}

    parameters = []

    # Regular parameters 1-8
    for pid in range(1, 9):
        if pid in raw_by_id:
            p = raw_by_id[pid]
            parameters.append(ParameterScore(
                parameter_id   = pid,
                parameter_name = p.get("parameter_name", PARAM_NAMES[pid]),
                score          = p.get("score", 0),
                points         = p.get("points", 0.0),
                justification  = p.get("justification", "Not evaluated")
            ))
        else:
            parameters.append(ParameterScore(
                parameter_id   = pid,
                parameter_name = PARAM_NAMES[pid],
                score          = 0,
                points         = 0.0,
                justification  = "Parameter not evaluated — manual review required"
            ))

    # Penalty parameters 9 and 10 — only present for genuine interviews
    if interview_type != "fake":
        for pid in (9, 10):
            if pid in raw_by_id:
                p = raw_by_id[pid]
                parameters.append(ParameterScore(
                    parameter_id   = pid,
                    parameter_name = p.get("parameter_name", PARAM_NAMES[pid]),
                    score          = p.get("score", 1),
                    points         = p.get("points", 0.0),
                    justification  = p.get("justification", "Not evaluated")
                ))
            else:
                # Stage 3 failed to produce them — default to no penalty
                parameters.append(ParameterScore(
                    parameter_id   = pid,
                    parameter_name = PARAM_NAMES[pid],
                    score          = 1,
                    points         = 0.0,
                    justification  = "Parameter not evaluated — manual review required"
                ))

    return PartResult(
        part              = part,
        interview_type    = InterviewType(interview_type),
        final_score       = final_score,
        total_questions   = coverage_summary.get("total_questions", 0),
        questions_asked   = coverage_summary.get("questions_asked", 0),
        questions_skipped = coverage_summary.get("questions_skipped", 0),
        questions_matched = coverage_summary.get("questions_matched", 0),
        coverage_percent  = coverage_summary.get("coverage_percent", 0.0),
        match_percent     = coverage_summary.get("match_percent", 0.0),
        mismatched_list   = coverage_summary.get("mismatched_list", []),
        parameters        = parameters,
        fake_indicators   = scoring.get("fake_indicators", []),
        overall_notes     = scoring.get("overall_notes", ""),
        needs_review      = needs_review
    )


def detect_gps_flag(metadata: dict) -> tuple:
    notes = []

    village_distance = metadata.get("village_distance", "")
    if isinstance(village_distance, str) and "gps" in village_distance.lower():
        notes.append(f"village_distance: {village_distance}")

    for field in ("startlat", "startlong", "endlat", "endlong"):
        if metadata.get(field) is None:
            notes.append(f"{field} is null")

    movement = metadata.get("movement", "")
    if str(movement) == "0":
        notes.append("no movement detected during interview")

    if notes:
        return True, "; ".join(notes)
    return False, ""


def validate_and_normalize(
    stage3_output_1: dict,
    stage3_output_2: dict
) -> AuditResult:
    metadata = stage3_output_1.get("metadata", {})

    part1 = build_part_result(stage3_output_1)
    part2 = build_part_result(stage3_output_2)

    if part1.interview_type == InterviewType.FAKE or part2.interview_type == InterviewType.FAKE:
        combined_score = 0.0
    else:
        combined_score = round((part1.final_score + part2.final_score) / 2, 1)

    needs_review = part1.needs_review or part2.needs_review

    gps_flag, gps_note = detect_gps_flag(metadata)
    if gps_flag:
        needs_review = True

    return AuditResult(
        interview_id   = stage3_output_1.get("interview_id", "unknown"),
        surveyor       = metadata.get("surveyor", "unknown"),
        date           = metadata.get("date", ""),
        gps_flag       = gps_flag,
        gps_note       = gps_note,
        part1          = part1,
        part2          = part2,
        combined_score = combined_score,
        needs_review   = needs_review
    )