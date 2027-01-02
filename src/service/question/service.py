import logging
from collections.abc import Sequence
from uuid import UUID

from src.config import settings
from src.service.question.models import Question, QuestionStatus
from src.service.question.repository import get_published_question, list_published_questions, save_question
from src.service.question.schemas import (
    CreateQuestionRequest,
    QuestionDetail,
    QuestionFilters,
    QuestionPage,
    QuestionSummary,
)
from src.service.question.search import SearchUnavailableError, hybrid_search

logger = logging.getLogger("uvicorn.error")


async def create_question(data: CreateQuestionRequest) -> UUID:
    topic_slugs = sorted(set(data.topics))
    question = Question(
        interview_type=data.interview_type,
        title=data.title,
        prompt=data.prompt,
        difficulty=data.difficulty,
        status=QuestionStatus.PUBLISHED,
        details=data.details.model_dump(mode="json"),
        topic_search_text=" ".join(slug.replace("-", " ") for slug in topic_slugs),
    )
    return await save_question(question, data.rubric.model_dump(mode="json"), topic_slugs)


async def get_question(question_id: UUID) -> QuestionDetail | None:
    question = await get_published_question(question_id)
    if question is None:
        return None
    return QuestionDetail.model_validate(question)


async def find_questions(filters: QuestionFilters) -> Sequence[Question]:
    """Return up to limit + 1 questions for the requested page."""
    if filters.q and settings.openai_api_key:
        try:
            ranked = await hybrid_search(filters)
            return ranked[filters.offset : filters.offset + filters.limit + 1]
        except SearchUnavailableError:
            logger.warning("Hybrid search unavailable. Using keyword search.", exc_info=True)
    return await list_published_questions(filters)


async def browse_questions(filters: QuestionFilters) -> QuestionPage:
    questions = await find_questions(filters)
    return QuestionPage(
        items=[QuestionSummary.model_validate(question) for question in questions[:filters.limit]],
        limit=filters.limit,
        offset=filters.offset,
        has_more=len(questions) > filters.limit,
    )
