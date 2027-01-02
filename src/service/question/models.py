from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import Column, Computed, DateTime, ForeignKey, Index, String, Table, Text, Uuid, func
from sqlalchemy import Enum as SqlEnum
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.base import Base


class QuestionDifficulty(StrEnum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"


class QuestionStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


question_topics = Table(
    "question_topics",
    Base.metadata,
    Column("question_id", Uuid(), ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True),
    Column("topic_slug", String(64), ForeignKey("topics.slug"), primary_key=True),
    Index("ix_question_topics_topic_slug", "topic_slug", "question_id"),
)


class Topic(Base):
    __tablename__ = "topics"

    slug: Mapped[str] = mapped_column(String(64), primary_key=True)


class Question(Base):
    __tablename__ = "questions"
    __table_args__ = (
        Index("ix_questions_search_vector", "search_vector", postgresql_using="gin"),
        Index("ix_questions_catalog", "status", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    interview_type: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(String(200))
    prompt: Mapped[str] = mapped_column(Text)
    difficulty: Mapped[QuestionDifficulty] = mapped_column(
        SqlEnum(
            QuestionDifficulty,
            values_callable=lambda values: [value.value for value in values],
            native_enum=False,
            create_constraint=True,
            name="ck_questions_difficulty",
        )
    )
    status: Mapped[QuestionStatus] = mapped_column(
        SqlEnum(
            QuestionStatus,
            values_callable=lambda values: [value.value for value in values],
            native_enum=False,
            create_constraint=True,
            name="ck_questions_status",
        ),
        server_default=QuestionStatus.DRAFT.value,
    )
    details: Mapped[dict] = mapped_column(JSONB)
    topic_search_text: Mapped[str] = mapped_column(Text, server_default="", deferred=True)
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(
            """
            setweight(to_tsvector('english', title), 'A') ||
            setweight(to_tsvector('english', topic_search_text), 'B') ||
            setweight(to_tsvector('english', prompt), 'C')
            """,
            persisted=True,
        ),
        deferred=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    topics: Mapped[list[Topic]] = relationship(
        secondary=question_topics, order_by=Topic.slug, lazy="raise"
    )


class QuestionRubric(Base):
    __tablename__ = "question_rubrics"

    question_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True
    )
    content: Mapped[dict] = mapped_column(JSONB)

    question: Mapped[Question] = relationship()


class QuestionEmbedding(Base):
    __tablename__ = "question_embeddings"

    question_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True
    )
    model: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(VECTOR(1536))
