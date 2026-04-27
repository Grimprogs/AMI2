# -*- coding: utf-8 -*-
import vertexai
from vertexai.generative_models import GenerativeModel, Part
import os
import time
from typing import List
from chunker import AudioChunk


DIARIZATION_PROMPT = """You are an expert audio transcription and speaker diarization system for Indian HSA (Health and Skill Assessment) survey interviews.

This audio contains a survey interview conducted primarily in Marathi, with some Hindi and English mixed in.
There may be MORE THAN TWO speakers present. Identify each distinct speaker separately.

Label speakers as follows:
- SURVEYOR: The field interviewer asking the survey questions
- RESPONDENT_1, RESPONDENT_2, RESPONDENT_3 ...: Each distinct respondent or other person speaking

If only one respondent is present, use RESPONDENT_1.
Do NOT merge multiple distinct voices into one label.

Your task:
1. Transcribe every word spoken, in the original language using native script. Do not translate.
   - Marathi words: use Devanagari script
   - Hindi words: use Devanagari script
   - English words: keep as-is in Latin script
2. Label each utterance with the correct speaker: SURVEYOR, RESPONDENT_1, RESPONDENT_2, etc.
3. Include timestamps in seconds for each utterance
4. If a speaker is unclear, use UNKNOWN

Return ONLY a JSON array in this exact format, no other text:
[
  {
    "speaker": "SURVEYOR",
    "text": "transcribed text here",
    "start_sec": 0.0,
    "end_sec": 4.2
  },
  {
    "speaker": "RESPONDENT_1",
    "text": "transcribed text here",
    "start_sec": 4.5,
    "end_sec": 6.8
  }
]

Important rules:
- Never skip any spoken content
- Preserve filler words (um, uh, haan, ho, nahi, accha, etc.)
- Questions in this survey are trilingual (Marathi/English/Hindi) - transcribe whichever language the surveyor actually speaks
- If the surveyor reads answer options aloud to prompt the respondent, still transcribe it
- Mark very short unclear segments as {"speaker": "UNKNOWN", "text": "[inaudible]", ...}
- Registration audio (Part 1) will contain surveyor collecting personal details: mobile number, DOB, gender, area, occupation
- Survey audio (Part 2) will contain health and skill-related questions about government schemes, farming, healthcare
- Assign a new RESPONDENT_N label for each distinctly different voice - do not collapse multiple voices into one
"""


def transcribe_chunk(
    chunk: AudioChunk,
    gcp_project: str,
    gcp_location: str = "us-central1",
    retries: int = 3
) -> list:
    """
    Send one audio chunk to Gemini Flash (via Vertex AI) for transcription
    and diarization.

    Authentication uses Application Default Credentials (ADC).
    Run `gcloud auth application-default login` locally, or attach a
    service account with the `Vertex AI User` role in production.

    This function is safe to call from multiple threads simultaneously —
    vertexai.init() is idempotent and the GenerativeModel is stateless.

    Args:
        chunk:        AudioChunk with .file_path, .start_ms, .end_ms, .index
        gcp_project:  GCP project ID
        gcp_location: Vertex AI region (default: us-central1)
        retries:      Number of retry attempts on failure

    Returns:
        List of utterance dicts with speaker / text / start_sec / end_sec.
    """
    vertexai.init(project=gcp_project, location=gcp_location)
    model = GenerativeModel("gemini-2.5-flash")

    for attempt in range(retries):
        try:
            # Read the WAV chunk from disk and send it inline as base64.
            # For large files (>20 MB) prefer uploading to GCS first and
            # using Part.from_uri("gs://bucket/path.wav", mime_type="audio/wav").
            with open(chunk.file_path, "rb") as f:
                audio_bytes = f.read()

            audio_part = Part.from_data(data=audio_bytes, mime_type="audio/wav")

            response = model.generate_content([DIARIZATION_PROMPT, audio_part])

            import json
            raw = response.text.strip()
            if raw.startswith("```"):
                raw = raw.split("```")[1]
                if raw.startswith("json"):
                    raw = raw[4:]
            raw = raw.strip()

            utterances = json.loads(raw)

            chunk_start_sec = chunk.start_ms / 1000.0
            for utt in utterances:
                utt["start_sec"]   += chunk_start_sec
                utt["end_sec"]     += chunk_start_sec
                utt["chunk_index"]  = chunk.index

            return utterances

        except Exception as e:
            print(f"Attempt {attempt + 1} failed for chunk {chunk.index}: {e}")
            if attempt < retries - 1:
                time.sleep(5 * (attempt + 1))
            else:
                return [{
                    "speaker":     "ERROR",
                    "text":        f"[Transcription failed: {str(e)}]",
                    "start_sec":   chunk.start_ms / 1000.0,
                    "end_sec":     chunk.end_ms   / 1000.0,
                    "chunk_index": chunk.index
                }]