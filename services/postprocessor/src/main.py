# -*- coding: utf-8 -*-
import os
import json
import boto3
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), "../../../"))

from dotenv import load_dotenv
load_dotenv()

from validator import validate_and_normalize
from rds_writer import write_audit_result
from notifier import send_review_notification

s3  = boto3.client("s3",  region_name="ap-south-1")
sqs = boto3.client("sqs", region_name="ap-south-1")

OUTPUT_BUCKET = os.environ["OUTPUT_BUCKET"]
SQS_QUEUE_URL = os.environ["SQS_POSTPROC_URL"]


def process_job(job: dict) -> dict:
    interview_id  = job["interview_id"]
    scoring_key_1 = job["scoring_key_1"]
    scoring_key_2 = job["scoring_key_2"]
    print(f"[PostProc] Starting HSA job: {interview_id}")

    # -- 1. Load both Stage 3 outputs ---------------------------------------
    resp1          = s3.get_object(Bucket=OUTPUT_BUCKET, Key=scoring_key_1)
    stage3_output1 = json.loads(resp1["Body"].read().decode("utf-8"))

    resp2          = s3.get_object(Bucket=OUTPUT_BUCKET, Key=scoring_key_2)
    stage3_output2 = json.loads(resp2["Body"].read().decode("utf-8"))

    # -- 2. Validate and normalize ------------------------------------------
    try:
        result = validate_and_normalize(stage3_output1, stage3_output2)
        print(f"[PostProc] Validated: {interview_id} "
              f"| Combined: {result.combined_score} "
              f"| P1({result.part1.part}): {result.part1.final_score} "
              f"| P2({result.part2.part}): {result.part2.final_score} "
              f"| GPS: {result.gps_flag}")
    except Exception as e:
        print(f"[PostProc] Validation error for {interview_id}: {e}")
        raise

    # -- 3. Write to RDS (disabled)
    # write_audit_result(result)

    # -- 4. Save final combined audit.json to S3 ----------------------------
    def part_to_dict(part):
        params = []
        for p in part.parameters:
            param_dict = {
                "parameter_id":   p.parameter_id,
                "parameter_name": p.parameter_name,
                "score":          p.score,
                "points":         p.points,
                "justification":  p.justification
            }
            # Include extra fields for penalty parameters if present
            # (stored in the raw scoring dict, not on ParameterScore model)
            params.append(param_dict)

        return {
            "part":              part.part,
            "interview_type":    part.interview_type.value,
            "final_score":       part.final_score,
            "total_questions":   part.total_questions,
            "questions_asked":   part.questions_asked,
            "questions_skipped": part.questions_skipped,
            "questions_matched": part.questions_matched,
            "coverage_percent":  part.coverage_percent,
            "match_percent":     part.match_percent,
            "mismatched_list":   part.mismatched_list,
            "needs_review":      part.needs_review,
            "overall_notes":     part.overall_notes,
            "fake_indicators":   part.fake_indicators,
            "parameters":        params
        }

    final_output = {
        "interview_id":   result.interview_id,
        "surveyor":       result.surveyor,
        "date":           result.date,
        "combined_score": result.combined_score,
        "needs_review":   result.needs_review,
        "gps_flag":       result.gps_flag,
        "gps_note":       result.gps_note,
        "part1":          part_to_dict(result.part1),
        "part2":          part_to_dict(result.part2)
    }

    final_key = f"final-output/{interview_id}/audit.json"
    s3.put_object(
        Bucket      = OUTPUT_BUCKET,
        Key         = final_key,
        Body        = json.dumps(final_output, ensure_ascii=False, indent=2),
        ContentType = "application/json"
    )
    print(f"[PostProc] Final audit saved: s3://{OUTPUT_BUCKET}/{final_key}")

    # -- 5. Write job complete marker ---------------------------------------
    s3.put_object(
        Bucket = OUTPUT_BUCKET,
        Key    = f"job-markers/{interview_id}.complete",
        Body   = b"done"
    )

    # -- 6. Send SNS if review needed ---------------------------------------
    send_review_notification(result)

    return {
        "interview_id":   interview_id,
        "combined_score": result.combined_score,
        "final_key":      final_key
    }


def poll_and_process():
    print("[PostProc] Polling SQS...")
    while True:
        response = sqs.receive_message(
            QueueUrl            = SQS_QUEUE_URL,
            MaxNumberOfMessages = 1,
            WaitTimeSeconds     = 20,
            VisibilityTimeout   = 120
        )
        messages = response.get("Messages", [])
        if not messages:
            continue

        message        = messages[0]
        receipt_handle = message["ReceiptHandle"]

        try:
            job    = json.loads(message["Body"])
            result = process_job(job)
            print(f"[PostProc] Complete: {result}")
            sqs.delete_message(
                QueueUrl      = SQS_QUEUE_URL,
                ReceiptHandle = receipt_handle
            )
        except Exception as e:
            print(f"[PostProc] Failed: {e}")


def lambda_handler(event, context):
    results = []
    for record in event.get("Records", []):
        try:
            job    = json.loads(record["body"])
            result = process_job(job)
            results.append(result)
        except Exception as e:
            print(f"[PostProc] Lambda record failed: {e}")
            raise
    return {"processed": len(results), "results": results}


if __name__ == "__main__":
    poll_and_process()