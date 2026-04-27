# -*- coding: utf-8 -*-
import os
import json
import boto3
import tempfile
import traceback
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

s3  = boto3.client("s3",  region_name="ap-south-1")
sqs = boto3.client("sqs", region_name="ap-south-1")

OUTPUT_BUCKET  = os.environ["OUTPUT_BUCKET"]
SQS_QUEUE_URL  = os.environ["SQS_QUEUE_URL"]
SQS_STAGE2_URL = os.environ["SQS_STAGE2_URL"]

sys.path.insert(0, "/app/shared")
sys.path.insert(0, "/app/src")

from chunker    import chunk_audio
from gemini_asr import transcribe_chunk
from assembler  import (
    assemble_transcript,
    identify_speakers,
    filter_transcript,
    compute_transcript_stats
)

# ---------------------------------------------------------------------------
# Cached GCP project (avoid repeated Secrets Manager round-trips)
# ---------------------------------------------------------------------------
_GCP_PROJECT_CACHE = None


def get_gcp_project() -> str:
    global _GCP_PROJECT_CACHE
    if _GCP_PROJECT_CACHE:
        return _GCP_PROJECT_CACHE

    if os.environ.get("GCP_PROJECT"):
        _GCP_PROJECT_CACHE = os.environ["GCP_PROJECT"]
        return _GCP_PROJECT_CACHE

    secrets = boto3.client("secretsmanager", region_name="ap-south-1")
    secret  = json.loads(
        secrets.get_secret_value(
            SecretId="survey-audit/gcp-project"
        )["SecretString"]
    )
    _GCP_PROJECT_CACHE = secret["GCP_PROJECT"]
    return _GCP_PROJECT_CACHE


def get_audio_duration(local_path: str) -> float:
    """Return duration in seconds using ffprobe."""
    import subprocess
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", local_path],
        capture_output=True, text=True
    )
    return float(result.stdout.strip())


# ---------------------------------------------------------------------------
# Parallel chunk transcription
# ---------------------------------------------------------------------------

def transcribe_all_chunks(
    chunks,
    gcp_project: str,
    gcp_location: str = "us-central1",
    max_workers: int = 6
) -> list:
    """
    Transcribe all chunks for one audio part in parallel using a thread pool.
    Results are reassembled in original chunk order.

    max_workers=6 is a safe default; tune based on your Vertex AI quota.
    Each worker makes one blocking Gemini API call, so this is I/O-bound —
    threading (not multiprocessing) is the right tool here.
    """
    results = [None] * len(chunks)

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(
                transcribe_chunk, chunk, gcp_project, gcp_location
            ): chunk.index
            for chunk in chunks
        }
        for future in as_completed(futures):
            idx = futures[future]
            try:
                results[idx] = future.result()
            except Exception as e:
                print(f"[Stage1] Chunk {idx} transcription failed: {e}")
                results[idx] = [{
                    "speaker":     "ERROR",
                    "text":        f"[Transcription failed: {str(e)}]",
                    "start_sec":   chunks[idx].start_ms / 1000.0,
                    "end_sec":     chunks[idx].end_ms   / 1000.0,
                    "chunk_index": idx
                }]

    return results


# ---------------------------------------------------------------------------
# Core transcription pipeline for one audio part
# ---------------------------------------------------------------------------

def transcribe_audio(
    audio_local: str,
    part_label:  str,
    tmpdir:      str,
    gcp_project: str
) -> dict:
    """
    Given an already-downloaded local audio file, chunk it, transcribe via
    Gemini (parallel), assemble, identify speakers, filter to
    SURVEYOR + primary RESPONDENT only, compute stats.

    NOTE: audio_local must already exist on disk — downloading is the
    caller's responsibility so both parts can be fetched concurrently.

    Returns:
        {
            "transcript": [...],
            "stats":      {...},
            "speaker_info": {
                "surveyor_raw_label": str,
                "primary_raw_label":  str,
                "talk_times":         {label: float}
            }
        }
    """
    chunks_dir = os.path.join(tmpdir, f"chunks_{part_label}")
    print(f"[Stage1] Chunking {part_label}...")
    chunks = chunk_audio(audio_local, chunks_dir)
    print(f"[Stage1] {len(chunks)} chunks for {part_label} — transcribing in parallel...")

    all_utterances = transcribe_all_chunks(chunks, gcp_project)
    print(f"[Stage1] {part_label} — all chunks done")

    raw_transcript = assemble_transcript(all_utterances)

    surveyor_label, primary_label, talk_times = identify_speakers(raw_transcript)

    filtered = filter_transcript(raw_transcript, surveyor_label, primary_label)

    stats = compute_transcript_stats(filtered)
    print(f"[Stage1] {part_label} done. "
          f"Raw speakers: {list(talk_times.keys())} | "
          f"Kept: {surveyor_label}, {primary_label} | "
          f"Stats: {stats}")

    return {
        "transcript": filtered,
        "stats":      stats,
        "speaker_info": {
            "surveyor_raw_label": surveyor_label,
            "primary_raw_label":  primary_label,
            "talk_times":         {k: round(v, 1) for k, v in talk_times.items()}
        }
    }


# ---------------------------------------------------------------------------
# Main job processor
# ---------------------------------------------------------------------------

def process_job(job):
    interview_id = job["interview_id"]
    input_bucket = job["bucket"]
    audio_key_1  = job["audio_key_1"]
    audio_key_2  = job["audio_key_2"]
    survey_key   = job["survey_key"]

    print(f"[Stage1] Starting HSA job: {interview_id}")

    gcp_project = get_gcp_project()

    with tempfile.TemporaryDirectory() as tmpdir:

        # -- Load survey JSON (fast, do first) --------------------------------
        survey_local = os.path.join(tmpdir, "survey.json")
        print(f"[Stage1] Downloading survey JSON: {survey_key}")
        s3.download_file(input_bucket, survey_key, survey_local)

        with open(survey_local, "rb") as f:
            raw = f.read()
        survey_data = json.loads(raw.decode("utf-8-sig"))
        print(f"[Stage1] Survey JSON parsed OK. Keys: {list(survey_data.keys())}")

        metadata = {
            "interview_id":         interview_id,
            "surveyor":             survey_data.get("surveyor", ""),
            "date":                 survey_data.get("date", ""),
            "time":                 survey_data.get("time", ""),
            "timedifference":       survey_data.get("timedifference", ""),
            "movement":             survey_data.get("movement", ""),
            "vflag":                survey_data.get("vflag", None),
            "village":              survey_data.get("village", ""),
            "village_distance":     survey_data.get("village_distance", ""),
            "startlat":             survey_data.get("startlat", None),
            "startlong":            survey_data.get("startlong", None),
            "endlat":               survey_data.get("endlat", None),
            "endlong":              survey_data.get("endlong", None),
            "tldetails":            survey_data.get("tldetails", ""),
            "actualaddress":        survey_data.get("actualaddress", ""),
            "registration_details": survey_data.get("registration_details", [])
        }

        # -- Download both audio files concurrently ---------------------------
        local_1 = os.path.join(tmpdir, "audio_raw_1.wav")
        local_2 = os.path.join(tmpdir, "audio_raw_2.wav")

        print(f"[Stage1] Downloading both audio files in parallel...")
        with ThreadPoolExecutor(max_workers=2) as executor:
            dl1 = executor.submit(s3.download_file, input_bucket, audio_key_1, local_1)
            dl2 = executor.submit(s3.download_file, input_bucket, audio_key_2, local_2)
            dl1.result()
            dl2.result()
        print(f"[Stage1] Both audio files downloaded")

        # -- Auto-detect registration vs survey by duration -------------------
        dur1 = get_audio_duration(local_1)
        dur2 = get_audio_duration(local_2)
        print(f"[Stage1] Duration: key_1={dur1:.1f}s, key_2={dur2:.1f}s")

        if dur1 <= dur2:
            reg_local, srv_local = local_1, local_2
            reg_key,   srv_key   = audio_key_1, audio_key_2
        else:
            reg_local, srv_local = local_2, local_1
            reg_key,   srv_key   = audio_key_2, audio_key_1

        print(f"[Stage1] Registration: {reg_key} | Survey: {srv_key}")

        # -- Transcribe Part 1 and Part 2 concurrently ------------------------
        # Each part internally parallelises its own chunk transcription, so
        # this gives us two levels of parallelism:
        #   outer: part1 and part2 run simultaneously
        #   inner: all chunks within each part run simultaneously
        print(f"[Stage1] Transcribing both parts in parallel...")
        with ThreadPoolExecutor(max_workers=2) as executor:
            fut1 = executor.submit(
                transcribe_audio, reg_local, "part1", tmpdir, gcp_project
            )
            fut2 = executor.submit(
                transcribe_audio, srv_local, "part2", tmpdir, gcp_project
            )
            part1 = fut1.result()
            part2 = fut2.result()

        # -- Build output payloads --------------------------------------------
        output_1 = {
            "interview_id":         interview_id,
            "part":                 "registration",
            "stage":                "stage1_complete",
            "metadata":             metadata,
            "registration_details": survey_data.get("registration_details", []),
            "audioanswers":         [],
            "transcript":           part1["transcript"],
            "stats":                part1["stats"],
            "speaker_info":         part1["speaker_info"]
        }

        output_2 = {
            "interview_id": interview_id,
            "part":         "survey",
            "stage":        "stage1_complete",
            "metadata":     metadata,
            "audioanswers": survey_data.get("audioanswers", []),
            "transcript":   part2["transcript"],
            "stats":        part2["stats"],
            "speaker_info": part2["speaker_info"]
        }

        out_key_1 = f"stage1-output/{interview_id}/transcript_1.json"
        out_key_2 = f"stage1-output/{interview_id}/transcript_2.json"

        body_1 = json.dumps(output_1, ensure_ascii=False, indent=2)
        body_2 = json.dumps(output_2, ensure_ascii=False, indent=2)

        # -- Upload both transcripts concurrently, then push SQS --------------
        print(f"[Stage1] Uploading both transcripts in parallel...")
        with ThreadPoolExecutor(max_workers=2) as executor:
            up1 = executor.submit(
                s3.put_object,
                Bucket=OUTPUT_BUCKET, Key=out_key_1,
                Body=body_1, ContentType="application/json"
            )
            up2 = executor.submit(
                s3.put_object,
                Bucket=OUTPUT_BUCKET, Key=out_key_2,
                Body=body_2, ContentType="application/json"
            )
            up1.result()
            up2.result()

        print(f"[Stage1] Uploaded: s3://{OUTPUT_BUCKET}/{out_key_1}")
        print(f"[Stage1] Uploaded: s3://{OUTPUT_BUCKET}/{out_key_2}")

        # SQS push only after both uploads confirmed
        sqs.send_message(
            QueueUrl    = SQS_STAGE2_URL,
            MessageBody = json.dumps({
                "interview_id":     interview_id,
                "transcript_key_1": out_key_1,
                "transcript_key_2": out_key_2
            })
        )
        print(f"[Stage1] Stage 2 job queued for {interview_id}")

        return {
            "interview_id":     interview_id,
            "transcript_key_1": out_key_1,
            "transcript_key_2": out_key_2
        }


# ---------------------------------------------------------------------------
# SQS polling loop
# ---------------------------------------------------------------------------

def poll_and_process():
    print("[Stage1] Polling SQS...")
    while True:
        response = sqs.receive_message(
            QueueUrl            = SQS_QUEUE_URL,
            MaxNumberOfMessages = 1,
            WaitTimeSeconds     = 20,
            VisibilityTimeout   = 600
        )
        messages = response.get("Messages", [])
        if not messages:
            continue

        message        = messages[0]
        receipt_handle = message["ReceiptHandle"]

        try:
            raw_body = message["Body"]
            print(f"[Stage1] Raw body: {repr(raw_body)}")
            job = json.loads(raw_body)
            print(f"[Stage1] Job parsed OK: {job}")
            result = process_job(job)
            print(f"[Stage1] Complete: {result}")
            sqs.delete_message(
                QueueUrl      = SQS_QUEUE_URL,
                ReceiptHandle = receipt_handle
            )
        except json.JSONDecodeError as e:
            print(f"[Stage1] JSON decode error: {e}")
        except Exception as e:
            print(f"[Stage1] Failed: {e}")
            print(f"[Stage1] Traceback:\n{traceback.format_exc()}")


if __name__ == "__main__":
    poll_and_process()