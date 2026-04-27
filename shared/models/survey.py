from pydantic import BaseModel
from typing import List, Optional, Tuple
from enum import Enum


class InterviewType(str, Enum):
    GENUINE = "genuine"
    FAKE = "fake"
    FORCED = "forced"


class QuestionCoverage(BaseModel):
    question_key: str
    answer_value: str
    was_asked: bool = False
    was_answered: bool = False
    surveyor_rushed: bool = False
    answer_prompted: bool = False
    notes: Optional[str] = None


class RatingParameter(BaseModel):
    parameter_id: int
    parameter_name: str
    score: int  # 1 to 5
    points: float  # score * 2.5
    justification: str


class AuditScore(BaseModel):
    interview_id: str
    interview_type: InterviewType
    total_score: float  # 0 to 100, or -25 for forced
    parameters: List[RatingParameter]
    question_coverage: List[QuestionCoverage]
    fake_indicators: List[str] = []
    forced_indicators: List[str] = []
    overall_notes: str = ""