import json
import boto3
from typing import List, Dict, Tuple
from shared.models.survey import QuestionCoverage


def load_survey_json(s3_bucket: str, s3_key: str) -> List[Tuple[str, str]]:
    """
    Load the survey JSON uploaded by the preprocessing team.
    Returns list of (answer_value, question_key) tuples.
    """
    s3 = boto3.client("s3", region_name="ap-south-1")
    response = s3.get_object(Bucket=s3_bucket, Key=s3_key)
    data = json.loads(response["Body"].read().decode("utf-8"))
    return data.get("audioanswers", [])


def build_question_coverage(audioanswers: List[Tuple[str, str]]) -> List[QuestionCoverage]:
    """
    Convert raw audioanswers into QuestionCoverage objects.
    Initially all marked as not verified — Stage 2 will fill these in.
    """
    coverage = []
    for pair in audioanswers:
        answer_value, question_key = pair[0], pair[1]
        coverage.append(QuestionCoverage(
            question_key=question_key,
            answer_value=answer_value,
            was_asked=False,
            was_answered=False,
        ))
    return coverage


def get_question_list(audioanswers: List[Tuple[str, str]]) -> List[str]:
    """Return just the question keys — used by Stage 2 for mapping."""
    return [pair[1] for pair in audioanswers]


def get_total_questions(audioanswers: List[Tuple[str, str]]) -> int:
    return len(audioanswers)