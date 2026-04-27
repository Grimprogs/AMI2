# -*- coding: utf-8 -*-
import os
import json
import boto3
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), "../../../"))

from dotenv import load_dotenv
load_dotenv()

from gemini_mapper import map_questions
from coverage_analyzer import analyze_coverage

s3  = boto3.client("s3",  region_name="ap-south-1")
sqs = boto3.client("sqs", region_name="ap-south-1")

OUTPUT_BUCKET  = os.environ["OUTPUT_BUCKET"]
SQS_QUEUE_URL  = os.environ["SQS_STAGE2_URL"]
SQS_STAGE3_URL = os.environ["SQS_STAGE3_URL"]


def get_api_key() -> str:
    if os.environ.get("GEMINI_API_KEY"):
        return os.environ["GEMINI_API_KEY"]
    secrets = boto3.client("secretsmanager", region_name="ap-south-1")
    secret  = json.loads(
        secrets.get_secret_value(
            SecretId="survey-audit/gemini-api-key"
        )["SecretString"]
    )
    return secret["GEMINI_API_KEY"]


def process_part(
    stage1_key: str,
    part:       str,
    api_key:    str
) -> dict:
    """
    Load one Stage 1 transcript, map it, return mapping output dict.
    part: "registration" or "survey"
    """
    response      = s3.get_object(Bucket=OUTPUT_BUCKET, Key=stage1_key)
    stage1_output = json.loads(response["Body"].read().decode("utf-8"))

    transcript           = stage1_output["transcript"]
    metadata             = stage1_output["metadata"]
    audioanswers         = stage1_output.get("audioanswers", [])
    registration_details = stage1_output.get("registration_details", [])

    interview_id = stage1_output["interview_id"]

    if part == "registration":
        print(f"[Stage2] Mapping registration part for {interview_id}...")
        coverage_raw = map_questions(
            transcript           = transcript,
            audioanswers         = [],
            api_key              = api_key,
            part                 = "registration",
            registration_details = registration_details
        )
        total_items = len(registration_details)
    else:
        print(f"[Stage2] Mapping survey part for {interview_id} "
              f"({len(audioanswers)} questions)...")
        coverage_raw = map_questions(
            transcript   = transcript,
            audioanswers = audioanswers,
            api_key      = api_key,
            part         = "survey"
        )
        total_items = len(audioanswers)

    coverage_summary = analyze_coverage(coverage_raw)

    print(f"[Stage2] {part} coverage: {coverage_summary['coverage_percent']}% | "
          f"match: {coverage_summary['match_percent']}%")

    return {
        "interview_id":     interview_id,
        "part":             part,
        "stage":            "stage2_complete",
        "metadata":         metadata,
        "audioanswers":     audioanswers,
        "registration_details": registration_details,
        "transcript":       transcript,
        "transcript_stats": stage1_output["stats"],
        "coverage_raw":     coverage_raw,
        "coverage_summary": coverage_summary,
        "fake_detection":   {"is_fake": False, "is_forced": False, "indicators": []}
    }


def process_job(job: dict) -> dict:
    interview_id    = job["interview_id"]
    transcript_key_1 = job["transcript_key_1"]   # registration
    transcript_key_2 = job["transcript_key_2"]   # survey
    print(f"[Stage2] Starting HSA job: {interview_id}")

    api_key = get_api_key()

    # -- Process Part 1 — registration --------------------------------------
    output_1 = process_part(transcript_key_1, "registration", api_key)

    out_key_1 = f"stage2-output/{interview_id}/mapping_1.json"
    s3.put_object(
        Bucket      = OUTPUT_BUCKET,
        Key         = out_key_1,
        Body        = json.dumps(output_1, ensure_ascii=False, indent=2),
        ContentType = "application/json"
    )
    print(f"[Stage2] Uploaded: s3://{OUTPUT_BUCKET}/{out_key_1}")

    # -- Process Part 2 — survey --------------------------------------------
    output_2 = process_part(transcript_key_2, "survey", api_key)

    out_key_2 = f"stage2-output/{interview_id}/mapping_2.json"
    s3.put_object(
        Bucket      = OUTPUT_BUCKET,
        Key         = out_key_2,
        Body        = json.dumps(output_2, ensure_ascii=False, indent=2),
        ContentType = "application/json"
    )
    print(f"[Stage2] Uploaded: s3://{OUTPUT_BUCKET}/{out_key_2}")

    # -- Push single job to Stage 3 with both mapping keys ------------------
    stage3_job = {
        "interview_id": interview_id,
        "mapping_key_1": out_key_1,   # registration
        "mapping_key_2": out_key_2    # survey
    }
    sqs.send_message(
        QueueUrl    = SQS_STAGE3_URL,
        MessageBody = json.dumps(stage3_job)
    )
    print(f"[Stage2] Stage 3 job queued for {interview_id}")

    return {
        "interview_id":  interview_id,
        "mapping_key_1": out_key_1,
        "mapping_key_2": out_key_2
    }


def poll_and_process():
    print("[Stage2] Polling SQS...")
    while True:
        response = sqs.receive_message(
            QueueUrl            = SQS_QUEUE_URL,
            MaxNumberOfMessages = 1,
            WaitTimeSeconds     = 20,
            VisibilityTimeout   = 300
        )
        messages = response.get("Messages", [])
        if not messages:
            continue

        message        = messages[0]
        receipt_handle = message["ReceiptHandle"]

        try:
            job    = json.loads(message["Body"])
            result = process_job(job)
            print(f"[Stage2] Complete: {result}")
            sqs.delete_message(
                QueueUrl      = SQS_QUEUE_URL,
                ReceiptHandle = receipt_handle
            )
        except Exception as e:
            print(f"[Stage2] Failed: {e}")


if __name__ == "__main__":
    poll_and_process()