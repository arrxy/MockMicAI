from datetime import datetime
from math import isfinite
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints, field_validator

from src.service.question.models import QuestionDifficulty

InterviewType = Literal["dsa"]
NonBlankText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, pattern=r"^[^\x00]+$")
]
TopicSlug = Annotated[
    str, StringConstraints(max_length=64, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
]
SearchQuery = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=200, pattern=r"^[^\x00]*$")
]


def validate_example_json(value: JsonValue) -> JsonValue:
    if isinstance(value, dict):
        for key, item in value.items():
            validate_example_json(key)
            validate_example_json(item)
    elif isinstance(value, list):
        for item in value:
            validate_example_json(item)
    elif isinstance(value, str):
        if "\x00" in value:
            raise ValueError("Example text cannot contain null characters.")
        value.encode("utf-8")
    elif isinstance(value, float) and not isfinite(value):
        raise ValueError("Example numbers must be finite.")
    return value


class QuestionExample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input: JsonValue
    output: JsonValue
    explanation: NonBlankText | None = None

    check_json = field_validator("input", "output")(validate_example_json)


class DsaDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    examples: list[QuestionExample] = Field(min_length=1)
    constraints: list[NonBlankText]


class DsaAlternative(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approach: NonBlankText
    time_complexity: NonBlankText | None = None
    space_complexity: NonBlankText | None = None


class DsaRubric(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference_solution: NonBlankText
    expected_time_complexity: NonBlankText
    expected_space_complexity: NonBlankText
    accepted_alternatives: list[DsaAlternative]
    common_mistakes: list[NonBlankText]
    edge_cases: list[NonBlankText]
    hints: list[NonBlankText] = Field(min_length=1)


class CreateQuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interview_type: InterviewType = "dsa"
    title: NonBlankText = Field(max_length=200)
    prompt: NonBlankText
    difficulty: QuestionDifficulty
    details: DsaDetails
    topics: list[TopicSlug] = Field(default_factory=list, max_length=20)
    rubric: DsaRubric


class CreateQuestionResponse(BaseModel):
    question_id: UUID


class TopicResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    slug: str


class QuestionSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    interview_type: InterviewType
    title: str
    difficulty: QuestionDifficulty
    topics: list[TopicResponse]
    created_at: datetime


class QuestionDetail(QuestionSummary):
    prompt: str
    details: DsaDetails
    updated_at: datetime


class QuestionFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    q: SearchQuery | None = None
    interview_type: InterviewType | None = None
    difficulty: QuestionDifficulty | None = None
    topic: TopicSlug | None = None
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=2_147_483_647)


class QuestionPage(BaseModel):
    items: list[QuestionSummary]
    limit: int
    offset: int
    has_more: bool
