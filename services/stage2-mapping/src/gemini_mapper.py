# -*- coding: utf-8 -*-
import vertexai
from vertexai.generative_models import GenerativeModel
import json
import time
from typing import List, Dict, Any


MAPPING_PROMPT_SURVEY = """You are an expert survey quality auditor for Indian HSA (Health and Skill Assessment) surveys.

You will be given:
1. A diarized transcript of a survey interview in Marathi/Hindi/English (romanized)
2. A list of survey questions with their recorded answers from the app

Your task is to verify whether each question was genuinely asked and answered during the interview.

For each question, determine:
- was_asked: Did the SURVEYOR actually ask this question? (true/false)
- was_answered: Did the RESPONDENT give a response? (true/false)
- answer_matches: Does what the RESPONDENT said match the recorded answer in the app? (true/false)
- answer_prompted: Did the surveyor read out or suggest the answer to the respondent? (true/false)
- surveyor_rushed: Did the surveyor rush through this question without waiting for a proper response? (true/false)
- evidence: A short quote from the transcript that supports your finding (max 20 words)

Note: Questions are trilingual (Marathi/Hindi/English). The surveyor may ask in any of the three languages.
The recorded answer in the app is the ground truth — verify if the spoken response matches it.

TRANSCRIPT:
{transcript_text}

SURVEY QUESTIONS TO VERIFY:
{questions_list}

Return ONLY a JSON array in this exact format, no other text:
[
  {{
    "question_key": "ARE YOU OR ANY OF YOUR FAMILY MEMBER FACING ANY HEALTH PROBLEM",
    "expected_answer": "NO",
    "was_asked": true,
    "was_answered": true,
    "answer_matches": true,
    "answer_prompted": false,
    "surveyor_rushed": false,
    "evidence": "Surveyor asked health problem question and respondent said nahi nahi"
  }}
]

Be strict. If you cannot find clear evidence of a question being asked, mark was_asked as false.
If the spoken answer does not clearly match the recorded answer, mark answer_matches as false.
"""


MAPPING_PROMPT_REGISTRATION = """You are an expert survey quality auditor for Indian HSA (Health and Skill Assessment) surveys.

You will be given:
1. A diarized transcript of a REGISTRATION audio — surveyor collecting personal details from respondent
2. The registration details recorded in the app

Your task is to verify whether each registration detail was genuinely collected during the audio.

For each field, determine:
- was_asked: Did the SURVEYOR ask for this detail? (true/false)
- was_answered: Did the RESPONDENT provide this detail? (true/false)
- answer_matches: Does what the RESPONDENT said match the recorded value? (true/false)
- answer_prompted: Did the surveyor suggest or read out the value? (true/false)
- surveyor_rushed: Did the surveyor rush through without waiting? (true/false)
- evidence: A short quote from the transcript supporting your finding (max 20 words)

Note: Registration audio is in Marathi/Hindi/English. Surveyor collects: mobile number, date of birth, gender, area, occupation.

TRANSCRIPT:
{transcript_text}

REGISTRATION DETAILS TO VERIFY:
{questions_list}

Return ONLY a JSON array in this exact format, no other text:
[
  {{
    "question_key": "MOBILE NUMBER",
    "expected_answer": "8605900846",
    "was_asked": true,
    "was_answered": true,
    "answer_matches": true,
    "answer_prompted": false,
    "surveyor_rushed": false,
    "evidence": "Surveyor asked mobile number and respondent said 8605900846"
  }}
]

Be strict. If you cannot find clear evidence of the detail being collected, mark was_asked as false.
"""

# ---------------------------------------------------------------------------
# Questions skipped from Gemini mapping — auto-passed, excluded from scoring
# ---------------------------------------------------------------------------

# Gender: detected via voice, no explicit question needed
_GENDER_KEYWORDS = ["gender", "लिंग"]

# Upload questions: app-side actions, not verifiable from audio
_AADHAR_KEYWORDS = ["upload adhar", "upload aadhar", "upload aadhaar", "आधार अपलोड"]
_PHOTO_KEYWORDS  = ["upload respondent's image", "upload respondent image",
                    "respondent photo", "फोटो अपलोड"]


def _is_gender_item(key_or_text: str) -> bool:
    t = key_or_text.lower()
    return any(kw in t for kw in _GENDER_KEYWORDS)


def _is_aadhar_item(key_or_text: str) -> bool:
    t = key_or_text.lower()
    return any(kw in t for kw in _AADHAR_KEYWORDS)


def _is_photo_item(key_or_text: str) -> bool:
    t = key_or_text.lower()
    return any(kw in t for kw in _PHOTO_KEYWORDS)


def _is_skipped_item(key_or_text: str) -> bool:
    """Returns True for any question that must be auto-passed and excluded from Gemini."""
    return (
        _is_gender_item(key_or_text)
        or _is_aadhar_item(key_or_text)
        or _is_photo_item(key_or_text)
    )


def _build_auto_pass_row(question_key: str, expected_answer: str) -> Dict[str, Any]:
    """
    Build an auto-passed coverage row for questions that are not verifiable
    from audio (gender, aadhar upload, photo upload).
    These rows are excluded from all deficiency lists in downstream scoring.
    """
    if _is_gender_item(question_key):
        evidence = "Gender detected via voice — auto-verified, no explicit question required."
    elif _is_aadhar_item(question_key):
        evidence = "Aadhar upload is an app-side action — auto-verified, not auditable from audio."
    else:
        evidence = "Photo upload is an app-side action — auto-verified, not auditable from audio."

    return {
        "question_key":    question_key,
        "expected_answer": expected_answer,
        "was_asked":       True,
        "was_answered":    True,
        "answer_matches":  True,
        "answer_prompted": False,
        "surveyor_rushed": False,
        "evidence":        evidence
    }


def format_transcript_for_prompt(transcript: List[Dict[str, Any]]) -> str:
    lines = []
    for utt in transcript:
        speaker = utt.get("speaker", "UNKNOWN")
        text    = utt.get("text", "")
        start   = utt.get("start_sec", 0)
        lines.append(f"[{start:.1f}s] {speaker}: {text}")
    return "\n".join(lines)


def format_audioanswers_for_prompt(audioanswers: List[List]) -> str:
    """Format survey audioanswers — each item is [answer_value, question_key].
    Gender items are excluded before calling this."""
    lines = []
    idx = 1
    for pair in audioanswers:
        answer_value = pair[0] if pair[0] is not None else "(no answer recorded)"
        question_key = pair[1]
        lines.append(f"{idx}. Question: {question_key} | Recorded answer: {answer_value}")
        idx += 1
    return "\n".join(lines)


def format_registration_for_prompt(registration_details: List[List]) -> str:
    """Format registration details — each item is [value, field_name].
    Gender items are excluded before calling this."""
    lines = []
    idx = 1
    for pair in registration_details:
        value      = pair[0] if pair[0] is not None else "(not recorded)"
        field_name = pair[1]
        lines.append(f"{idx}. Field: {field_name} | Recorded value: {value}")
        idx += 1
    return "\n".join(lines)


def map_questions(
    transcript:           List[Dict[str, Any]],
    audioanswers:         List[List],
    gcp_project:          str,
    gcp_location:         str = "us-central1",
    part:                 str = "survey",
    registration_details: List[List] = None,
    retries:              int = 3
) -> List[Dict[str, Any]]:
    """
    Map transcript against expected answers via Gemini on Vertex AI.

    Authentication uses Application Default Credentials (ADC).

    Gender question is excluded from Gemini entirely and auto-filled as
    always-true (detected via voice). The returned coverage_raw list preserves
    the original question order with the gender row inserted back in place.

    part="survey"       -> uses audioanswers + MAPPING_PROMPT_SURVEY
    part="registration" -> uses registration_details + MAPPING_PROMPT_REGISTRATION
    """
    vertexai.init(project=gcp_project, location=gcp_location)
    model = GenerativeModel("gemini-2.5-flash")

    transcript_text = format_transcript_for_prompt(transcript)

    if part == "registration":
        source          = registration_details or []
        key_fn          = lambda pair: pair[1]
        ans_fn          = lambda pair: pair[0]
        prompt_template = MAPPING_PROMPT_REGISTRATION
        format_fn       = format_registration_for_prompt
    else:
        source          = audioanswers
        key_fn          = lambda pair: pair[1]
        ans_fn          = lambda pair: pair[0]
        prompt_template = MAPPING_PROMPT_SURVEY
        format_fn       = format_audioanswers_for_prompt

    # -- Separate auto-passed items (gender, aadhar, photo) from the rest ----
    skipped_indices = {}   # original_index -> (question_key, expected_answer)
    filtered_source = []

    for i, pair in enumerate(source):
        q_key = key_fn(pair)
        if _is_skipped_item(q_key):
            skipped_indices[i] = (q_key, str(ans_fn(pair)) if ans_fn(pair) is not None else "")
        else:
            filtered_source.append(pair)

    # -- Call Gemini only for non-gender questions ---------------------------
    gemini_results = []

    if filtered_source:
        questions_text = format_fn(filtered_source)
        prompt         = prompt_template.format(
            transcript_text = transcript_text,
            questions_list  = questions_text
        )

        for attempt in range(retries):
            try:
                response = model.generate_content(prompt)
                raw = response.text.strip()
                if raw.startswith("```"):
                    raw = raw.split("```")[1]
                    if raw.startswith("json"):
                        raw = raw[4:]
                raw = raw.strip()
                gemini_results = json.loads(raw)
                break

            except Exception as e:
                print(f"[Stage2] Attempt {attempt + 1} failed ({part}): {e}")
                if attempt < retries - 1:
                    time.sleep(5 * (attempt + 1))
                else:
                    gemini_results = [
                        {
                            "question_key":    key_fn(pair),
                            "expected_answer": str(ans_fn(pair)),
                            "was_asked":       False,
                            "was_answered":    False,
                            "answer_matches":  False,
                            "answer_prompted": False,
                            "surveyor_rushed": False,
                            "evidence":        "Mapping failed — manual review required"
                        }
                        for pair in filtered_source
                    ]

    # -- Re-insert auto-passed rows at their original positions -------------
    gemini_iter    = iter(gemini_results)
    final_coverage = []

    for i, pair in enumerate(source):
        if i in skipped_indices:
            q_key, expected_ans = skipped_indices[i]
            final_coverage.append(_build_auto_pass_row(q_key, expected_ans))
        else:
            try:
                final_coverage.append(next(gemini_iter))
            except StopIteration:
                # Fallback if Gemini returned fewer rows than expected
                final_coverage.append({
                    "question_key":    key_fn(pair),
                    "expected_answer": str(ans_fn(pair)),
                    "was_asked":       False,
                    "was_answered":    False,
                    "answer_matches":  False,
                    "answer_prompted": False,
                    "surveyor_rushed": False,
                    "evidence":        "Mapping result missing — manual review required"
                })

    return final_coverage