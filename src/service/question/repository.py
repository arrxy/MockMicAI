from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import Select, exists, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import load_only, selectinload

from src.db.connection import SessionLocal
from src.service.question.models import (
    Question,
    QuestionEmbedding,
    QuestionRubric,
    QuestionStatus,
    Topic,
    question_topics,
)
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


def published[T: tuple](statement: Select[T], filters: QuestionFilters) -> Select[T]:
    """Apply visibility and the exact catalog filters."""
    statement = statement.where(Question.status == QuestionStatus.PUBLISHED)
    if filters.interview_type is not None:
        statement = statement.where(Question.interview_type == filters.interview_type)
    if filters.difficulty is not None:
        statement = statement.where(Question.difficulty == filters.difficulty)
    if filters.topic is not None:
        matching_topics = select(question_topics.c.question_id).where(
            question_topics.c.topic_slug == filters.topic
        )
        statement = statement.where(Question.id.in_(matching_topics))
    return statement


def select_summaries(filters: QuestionFilters) -> Select[tuple[Question]]:
    return published(select(Question), filters).options(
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


async def list_published_questions(filters: QuestionFilters) -> Sequence[Question]:
    statement = select_summaries(filters)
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


# The only text search may index, embed, or rerank. Never add rubric content.
search_text = func.concat_ws("\n", Question.title, Question.topic_search_text, Question.prompt)


async def list_published_summaries(filters: QuestionFilters, ids: list[UUID]) -> Sequence[Question]:
    async with SessionLocal() as session:
        return (await session.scalars(select_summaries(filters).where(Question.id.in_(ids)))).all()


async def list_published_ids(filters: QuestionFilters) -> Sequence[UUID]:
    async with SessionLocal() as session:
        return (await session.scalars(published(select(Question.id), filters))).all()


async def get_catalog_version() -> tuple[int, datetime | None]:
    """Return a value that changes when questions are published, edited, or archived."""
    statement = select(func.count(), func.max(Question.updated_at)).where(
        Question.status == QuestionStatus.PUBLISHED
    )
    async with SessionLocal() as session:
        count, updated_at = (await session.execute(statement)).one()
    return count, updated_at


async def list_search_corpus() -> list[tuple[UUID, str]]:
    statement = select(Question.id, search_text).where(Question.status == QuestionStatus.PUBLISHED)
    async with SessionLocal() as session:
        return [(question_id, text) for question_id, text in await session.execute(statement)]


async def get_search_texts(ids: list[UUID]) -> dict[UUID, str]:
    statement = select(Question.id, search_text).where(
        Question.id.in_(ids), Question.status == QuestionStatus.PUBLISHED
    )
    async with SessionLocal() as session:
        return {question_id: text for question_id, text in await session.execute(statement)}


async def rank_by_embedding(
    filters: QuestionFilters, vector: list[float], model: str, limit: int
) -> list[UUID]:
    statement = (
        published(select(Question.id), filters)
        .join(QuestionEmbedding, QuestionEmbedding.question_id == Question.id)
        .where(QuestionEmbedding.model == model)
        .order_by(QuestionEmbedding.embedding.cosine_distance(vector), Question.id)
        .limit(limit)
    )
    async with SessionLocal() as session:
        return list(await session.scalars(statement))


async def list_unembedded_texts(model: str, limit: int) -> list[tuple[UUID, str]]:
    # ponytail: does not notice edited text. Question edits must delete the embedding row.
    current = exists().where(
        QuestionEmbedding.question_id == Question.id, QuestionEmbedding.model == model
    )
    statement = (
        select(Question.id, search_text)
        .where(Question.status == QuestionStatus.PUBLISHED, ~current)
        .limit(limit)
    )
    async with SessionLocal() as session:
        return [(question_id, text) for question_id, text in await session.execute(statement)]


async def save_embeddings(vectors: dict[UUID, list[float]], model: str) -> None:
    statement = insert(QuestionEmbedding)
    statement = statement.on_conflict_do_update(
        index_elements=[QuestionEmbedding.question_id],
        set_={"model": statement.excluded.model, "embedding": statement.excluded.embedding},
    )
    rows = [
        {"question_id": question_id, "model": model, "embedding": vector}
        for question_id, vector in vectors.items()
    ]
    async with SessionLocal.begin() as session:
        await session.execute(statement, rows)
