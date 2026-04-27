# -*- coding: utf-8 -*-
"""
forced_scorer.py  —  services/stage3-scoring/src/
Computes Parameter 10: Forced / Probing Behaviour

Triggered (-25) if:
  questions_prompted >= 3  (surveyor gave / read out the answer to the respondent)

Source: coverage_summary["questions_prompted"] — already computed by Stage 2
(gemini_mapper.py sets answer_prompted=True when surveyor suggested or read
out the answer rather than waiting for the respondent to answer independently).

Interruption detection has been removed — answering-before-question behaviour
is now captured as "premature_response" in variation_scorer.py.
"""

from typing import List, Dict, Any

_FORCED_THRESHOLD = 3   # questions_prompted >= this triggers the penalty


def compute_forced_parameter(
    coverage_summary: Dict,
    transcript: List[Dict],   # kept in signature for API compatibility
    parameter_id: int = 10
) -> Dict[str, Any]:
    """
    coverage_summary : stage2_output["coverage_summary"]
    transcript       : stage2_output["transcript"]  (accepted but not used)
    """
    probing_count    = coverage_summary.get("questions_prompted", 0)
    forced_triggered = probing_count >= _FORCED_THRESHOLD

    if forced_triggered:
        justification = (
            f"Forced behaviour detected: surveyor prompted answers for "
            f"{probing_count} question(s) (threshold: {_FORCED_THRESHOLD}). "
            f"Penalty: -25 points."
        )
    else:
        justification = (
            f"No forced behaviour detected: surveyor prompted answers for only "
            f"{probing_count} question(s) (threshold: {_FORCED_THRESHOLD})."
        )

    return {
        "parameter_id":     parameter_id,
        "parameter_name":   "Forced / Probing Behaviour",
        "score":            0 if forced_triggered else 1,
        "points":           -25.0 if forced_triggered else 0.0,
        "probing_count":    probing_count,
        "forced_triggered": forced_triggered,
        "justification":    justification
    }