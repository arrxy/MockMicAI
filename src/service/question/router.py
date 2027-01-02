from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, status

from src.service.authentication.middleware import role_checked_route
from src.service.question.schemas import (
    CreateQuestionRequest,
    CreateQuestionResponse,
    QuestionDetail,
    QuestionFilters,
    QuestionPage,
)
from src.service.question.search import refresh_embeddings
from src.service.question.service import browse_questions, create_question, get_question
from src.service.user.models import UserRole

router = APIRouter(tags=["questions"])
admin_router = APIRouter(prefix="/questions", route_class=role_checked_route(UserRole.ADMIN))
catalog_router = APIRouter(
    prefix="/questions",
    route_class=role_checked_route(UserRole.USER, UserRole.ADMIN),
)


@admin_router.post("", status_code=status.HTTP_201_CREATED)
async def create(data: CreateQuestionRequest, background: BackgroundTasks) -> CreateQuestionResponse:
    question_id = await create_question(data)
    background.add_task(refresh_embeddings)
    return CreateQuestionResponse(question_id=question_id)


@catalog_router.get("")
async def browse(filters: Annotated[QuestionFilters, Query()]) -> QuestionPage:
    return await browse_questions(filters)


@catalog_router.get("/{question_id}")
async def read(question_id: UUID) -> QuestionDetail:
    question = await get_question(question_id)
    if question is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Question not found.")
    return question


router.include_router(admin_router)
router.include_router(catalog_router)
