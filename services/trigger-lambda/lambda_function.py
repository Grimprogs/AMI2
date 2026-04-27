# -*- coding: utf-8 -*-
import boto3
import json
import os
import re

s3  = boto3.client("s3",  region_name="ap-south-1")
sqs = boto3.client("sqs", region_name="ap-south-1")

SQS_QUEUE_URL = os.environ["SQS_QUEUE_URL"]
INPUT_BUCKET  = os.environ["INPUT_BUCKET"]
OUTPUT_BUCKET = os.environ.get("OUTPUT_BUCKET", "zprocessed-results")

# Updated HSA filename pattern: {id}_1_clean.wav, {id}_2_clean.wav, {id}.json
HSA_AUDIO_PATTERN = re.compile(r"^(\d+)_(1|2)\.wav$")
HSA_JSON_PATTERN  = re.compile(r"^(\d+)\.json$")


def extract_interview_id(key: str):
    """
    Extract interview ID from any HSA file variant.
    107964_1.wav  -> 107964
    107964_2.wav  -> 107964
    107964.json   -> 107964
    Returns None if key does not match HSA pattern.
    """
    filename = key.split("/")[-1]

    m = HSA_AUDIO_PATTERN.match(filename)
    if m:
        return m.group(1)

    m = HSA_JSON_PATTERN.match(filename)
    if m:
        return m.group(1)

    return None


def all_three_files_present(interview_id: str, bucket: str) -> bool:
    """Check that _1.wav, _2.wav, and .json are all in the bucket."""
    required = [
        f"{interview_id}_1.wav",
        f"{interview_id}_2.wav",
        f"{interview_id}.json"
    ]
    for key in required:
        if not object_exists(bucket, key):
            print(f"[Trigger] Missing: {key}")
            return False
    return True


def lambda_handler(event, context):
    for record in event["Records"]:
        uploaded_key = record["s3"]["object"]["key"]
        print(f"[Trigger] File uploaded: {uploaded_key}")

        interview_id = extract_interview_id(uploaded_key)
        if not interview_id:
            print(f"[Trigger] Ignoring non-HSA file: {uploaded_key}")
            continue

        if not all_three_files_present(interview_id, INPUT_BUCKET):
            print(f"[Trigger] Not all 3 files present yet for {interview_id}. Waiting.")
            continue

        if job_already_queued(interview_id):
            print(f"[Trigger] Job already queued for {interview_id}. Skipping.")
            continue

        job = {
            "interview_id":   interview_id,
            "audio_key_1":    f"{interview_id}_1.wav",   # registration
            "audio_key_2":    f"{interview_id}_2.wav",   # survey
            "survey_key":     f"{interview_id}.json",
            "bucket":         INPUT_BUCKET
        }

        sqs.send_message(
            QueueUrl    = SQS_QUEUE_URL,
            MessageBody = json.dumps(job)
        )
        mark_job_queued(interview_id)
        print(f"[Trigger] Job queued for interview: {interview_id}")


def object_exists(bucket, key):
    try:
        s3.head_object(Bucket=bucket, Key=key)
        return True
    except Exception:
        return False


def job_already_queued(interview_id):
    try:
        s3.head_object(
            Bucket=OUTPUT_BUCKET,
            Key=f"job-markers/{interview_id}.queued"
        )
        return True
    except Exception:
        return False


def mark_job_queued(interview_id):
    try:
        s3.put_object(
            Bucket=OUTPUT_BUCKET,
            Key=f"job-markers/{interview_id}.queued",
            Body=b""
        )
    except Exception as e:
        print(f"[Trigger] Warning: could not write job marker: {e}")

