from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import load_only, selectinload

from src.db.connection import SessionLocal
from src.service.question.models import Question, QuestionRubric, QuestionStatus, Topic, question_topics
from src.service.question.schemas import QuestionFilters


async def save_question(
    question: Question, rubric: dict, topic_slugs: list[str]
) -> UUID:
    async with SessionLocal.begin() as session:
        if topic_slugs:
            await session.execute(
                insert(Topic)
                .values([{"slug": slug} for slug in topic_slugs])
                .on_conflict_do_nothing(index_elements=[Topic.slug])
            )
            topics = await session.scalars(
                select(Topic).where(Topic.slug.in_(topic_slugs)).order_by(Topic.slug)
            )
            question.topics = list(topics)
        session.add(QuestionRubric(question=question, content=rubric))

    return question.id


async def get_published_question(question_id: UUID) -> Question | None:
    statement = (
        select(Question)
        .where(Question.id == question_id, Question.status == QuestionStatus.PUBLISHED)
        .options(selectinload(Question.topics))
    )
    async with SessionLocal() as session:
        return await session.scalar(statement)


async def list_published_questions(filters: QuestionFilters) -> Sequence[Question]:
    statement = (
        select(Question)
        .where(Question.status == QuestionStatus.PUBLISHED)
        .options(
            load_only(
                Question.id,
                Question.interview_type,
                Question.title,
                Question.difficulty,
                Question.created_at,
                raiseload=True,
            ),
            selectinload(Question.topics),
        )
    )
    if filters.interview_type is not None:
        statement = statement.where(Question.interview_type == filters.interview_type)
    if filters.difficulty is not None:
        statement = statement.where(Question.difficulty == filters.difficulty)
    if filters.topic is not None:
        matching_topics = select(question_topics.c.question_id).where(
            question_topics.c.topic_slug == filters.topic
        )
        statement = statement.where(Question.id.in_(matching_topics))
    if filters.q:
        query = func.websearch_to_tsquery("english", filters.q)
        statement = statement.where(Question.search_vector.bool_op("@@")(query)).order_by(
            func.ts_rank(Question.search_vector, query).desc()
        )

    statement = (
        statement.order_by(Question.created_at.desc(), Question.id.desc())
        .offset(filters.offset)
        .limit(filters.limit + 1)
    )
    async with SessionLocal() as session:
        return (await session.scalars(statement)).all()
