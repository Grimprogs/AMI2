# -*- coding: utf-8 -*-
import boto3
import json
import os

sns = boto3.client("sns", region_name="ap-south-1")

SNS_TOPIC_ARN = os.environ.get("SNS_TOPIC_ARN", "")


def send_review_notification(result) -> None:
    if not SNS_TOPIC_ARN:
        print("[PostProc] SNS_TOPIC_ARN not set — skipping notification")
        return

    if not result.needs_review:
        return

    reasons = []

    for part in (result.part1, result.part2):
        label = part.part.upper()

        if part.interview_type.value == "fake":
            reasons.append(f"FAKE INTERVIEW DETECTED ({label})")

        if part.final_score < 50 and part.interview_type.value == "genuine":
            reasons.append(f"Low score ({label}): {part.final_score}/100")

        if part.final_score == -1:
            reasons.append(f"Scoring failed ({label}) — manual review required")

        if part.fake_indicators:
            reasons.extend([f"[{label}] {i}" for i in part.fake_indicators])

        # Check penalty parameters (9 = variation, 10 = forced) for triggered flags
        for param in part.parameters:
            if param.parameter_id == 9 and param.points < 0:
                reasons.append(f"[{label}] Answer variation detected — audio vs transcript mismatch")
            if param.parameter_id == 10 and param.points < 0:
                reasons.append(f"[{label}] Forced/probing behaviour detected")

    if result.gps_flag:
        reasons.append(f"GPS issue: {result.gps_note}")

    message = {
        "interview_id":    result.interview_id,
        "surveyor":        result.surveyor,
        "date":            result.date,
        "combined_score":  result.combined_score,
        "part1_score":     result.part1.final_score,
        "part1_type":      result.part1.interview_type.value,
        "part2_score":     result.part2.final_score,
        "part2_type":      result.part2.interview_type.value,
        "gps_flag":        result.gps_flag,
        "gps_note":        result.gps_note,
        "reasons":         reasons,
        "action_required": "Please review this HSA interview in the QA dashboard"
    }

    p1 = result.part1.interview_type.value.upper()
    p2 = result.part2.interview_type.value.upper()
    subject = (
        f"[HSA AUDIT] Review — "
        f"Score: {result.combined_score} | "
        f"P1:{p1} P2:{p2} | "
        f"ID: {result.interview_id}"
    )

    sns.publish(
        TopicArn = SNS_TOPIC_ARN,
        Subject  = subject[:100],
        Message  = json.dumps(message, indent=2)
    )
    print(f"[PostProc] SNS notification sent for {result.interview_id}")