# -*- coding: utf-8 -*-
import os
import json
import boto3
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), "../../../"))

from dotenv import load_dotenv
load_dotenv()

from gemini_scorer import score_interview

s3  = boto3.client("s3",  region_name="ap-south-1")
sqs = boto3.client("sqs", region_name="ap-south-1")

OUTPUT_BUCKET    = os.environ["OUTPUT_BUCKET"]
SQS_QUEUE_URL    = os.environ["SQS_STAGE3_URL"]
SQS_POSTPROC_URL = os.environ["SQS_POSTPROC_URL"]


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


def score_part(mapping_key: str, api_key: str) -> dict:
    """Load one Stage 2 mapping output and score it."""
    response      = s3.get_object(Bucket=OUTPUT_BUCKET, Key=mapping_key)
    stage2_output = json.loads(response["Body"].read().decode("utf-8"))

    interview_id     = stage2_output["interview_id"]
    part             = stage2_output["part"]
    transcript       = stage2_output["transcript"]
    coverage_raw     = stage2_output["coverage_raw"]
    coverage_summary = stage2_output["coverage_summary"]
    metadata         = stage2_output["metadata"]
    fake_detection   = stage2_output["fake_detection"]
    audioanswers     = stage2_output.get("audioanswers", [])  # needed for variation scoring

    print(f"[Stage3] Scoring {part} for {interview_id}...")

    scoring_result = score_interview(
        transcript       = transcript,
        coverage_raw     = coverage_raw,
        coverage_summary = coverage_summary,
        metadata         = metadata,
        fake_detection   = fake_detection,
        audioanswers     = audioanswers,
        api_key          = api_key,
        part             = part
    )

    print(f"[Stage3] {part} score: {scoring_result['total_score']} "
          f"| type: {scoring_result['interview_type']}")

    return {
        "interview_id":         interview_id,
        "part":                 part,
        "stage":                "stage3_complete",
        "metadata":             metadata,
        "audioanswers":         audioanswers,
        "registration_details": stage2_output.get("registration_details", []),
        "transcript_stats":     stage2_output["transcript_stats"],
        "coverage_summary":     coverage_summary,
        "coverage_raw":         coverage_raw,
        "scoring":              scoring_result,
        "final_score":          scoring_result["total_score"],
        "interview_type":       scoring_result["interview_type"]
    }


def process_job(job: dict) -> dict:
    interview_id  = job["interview_id"]
    mapping_key_1 = job["mapping_key_1"]
    mapping_key_2 = job["mapping_key_2"]
    print(f"[Stage3] Starting HSA job: {interview_id}")

    api_key = get_api_key()

    output_1  = score_part(mapping_key_1, api_key)
    out_key_1 = f"stage3-output/{interview_id}/scoring_1.json"
    s3.put_object(
        Bucket      = OUTPUT_BUCKET,
        Key         = out_key_1,
        Body        = json.dumps(output_1, ensure_ascii=False, indent=2),
        ContentType = "application/json"
    )
    print(f"[Stage3] Uploaded: s3://{OUTPUT_BUCKET}/{out_key_1}")

    output_2  = score_part(mapping_key_2, api_key)
    out_key_2 = f"stage3-output/{interview_id}/scoring_2.json"
    s3.put_object(
        Bucket      = OUTPUT_BUCKET,
        Key         = out_key_2,
        Body        = json.dumps(output_2, ensure_ascii=False, indent=2),
        ContentType = "application/json"
    )
    print(f"[Stage3] Uploaded: s3://{OUTPUT_BUCKET}/{out_key_2}")

    sqs.send_message(
        QueueUrl    = SQS_POSTPROC_URL,
        MessageBody = json.dumps({
            "interview_id":  interview_id,
            "scoring_key_1": out_key_1,
            "scoring_key_2": out_key_2
        })
    )
    print(f"[Stage3] Postprocessor job queued for {interview_id}")

    return {
        "interview_id":  interview_id,
        "scoring_key_1": out_key_1,
        "scoring_key_2": out_key_2
    }


def poll_and_process():
    print("[Stage3] Polling SQS...")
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
            print(f"[Stage3] Complete: {result}")
            sqs.delete_message(
                QueueUrl      = SQS_QUEUE_URL,
                ReceiptHandle = receipt_handle
            )
        except Exception as e:
            print(f"[Stage3] Failed: {e}")


if __name__ == "__main__":
    poll_and_process()