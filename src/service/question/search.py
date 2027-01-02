"""Hybrid catalog search: BM25 + embeddings, merged with RRF, reranked by ColBERT.

Run `uv run python -m src.service.question.search` to backfill missing embeddings.
"""

import asyncio
import logging
from pathlib import Path
from uuid import UUID

import bm25s
import httpx
from fastembed import LateInteractionTextEmbedding
from py_rust_stemmers import SnowballStemmer

from src.config import settings
from src.service.question.models import Question
from src.service.question.repository import (
    get_catalog_version,
    get_search_texts,
    list_published_ids,
    list_published_summaries,
    list_search_corpus,
    list_unembedded_texts,
    rank_by_embedding,
    save_embeddings,
)
from src.service.question.schemas import QuestionFilters

logger = logging.getLogger("uvicorn.error")

EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_MAX_CHARS = 8_000  # Keeps long prompts under the model's 8192-token input limit.
CANDIDATES_PER_RETRIEVER = 50
RERANK_LIMIT = 20
RRF_K = 60
QUERY_EMBEDDING_TIMEOUT = 3
RERANK_TIMEOUT = 3

stemmer = SnowballStemmer("english")


class SearchUnavailableError(Exception):
    """A retrieval stage failed, so the caller should use keyword search."""


async def hybrid_search(filters: QuestionFilters) -> list[Question]:
    """Return the ranked candidate window. The caller paginates it."""
    try:
        async with asyncio.TaskGroup() as group:
            lexical = group.create_task(search_lexical(filters))
            semantic = group.create_task(search_semantic(filters))
    except* Exception as exc:
        raise SearchUnavailableError from exc

    fused = fuse(lexical.result(), semantic.result())
    ranked = await rerank(filters.q, fused[:RERANK_LIMIT]) + fused[RERANK_LIMIT:]
    questions = {question.id: question for question in await list_published_summaries(filters, ranked)}
    return [questions[question_id] for question_id in ranked if question_id in questions]


def fuse(*rankings: list[UUID]) -> list[UUID]:
    """Reciprocal rank fusion. Ties are broken by question ID."""
    scores: dict[UUID, float] = {}
    for ranking in rankings:
        for rank, question_id in enumerate(ranking, start=1):
            scores[question_id] = scores.get(question_id, 0) + 1 / (RRF_K + rank)
    return sorted(scores, key=lambda question_id: (-scores[question_id], question_id))


# --- Lexical retrieval ---


def tokenize(texts: list[str]) -> list[list[str]]:
    tokenized = bm25s.tokenize(
        texts, stemmer=stemmer.stem_words, return_ids=False, show_progress=False
    )
    # bm25s represents text without words as [""], which its index cannot look up.
    return [[token for token in tokens if token] for tokens in tokenized]


class LexicalIndex:
    def __init__(self, corpus: list[tuple[UUID, str]]) -> None:
        self.ids = [question_id for question_id, _ in corpus]
        tokens = tokenize([text for _, text in corpus])
        self.bm25 = None
        if any(tokens):
            self.bm25 = bm25s.BM25()
            self.bm25.index(tokens, show_progress=False)

    def search(self, query: str, eligible: set[UUID]) -> list[UUID]:
        tokens = tokenize([query])[0]
        if self.bm25 is None or not tokens:
            return []
        scores = self.bm25.get_scores(tokens).tolist()
        matches = [
            (-score, question_id)
            for question_id, score in zip(self.ids, scores, strict=True)
            if score > 0 and question_id in eligible
        ]
        return [question_id for _, question_id in sorted(matches)[:CANDIDATES_PER_RETRIEVER]]


# ponytail: each process rebuilds its whole index after any catalog change. Use a
# persistent BM25 index if the catalog size or publish rate makes that slow.
_lexical_index: tuple[object, LexicalIndex] | None = None


async def search_lexical(filters: QuestionFilters) -> list[UUID]:
    global _lexical_index
    # Read the version before the corpus so a concurrent publish triggers another rebuild.
    version = await get_catalog_version()
    cached = _lexical_index
    if cached is None or cached[0] != version:
        cached = (version, await asyncio.to_thread(LexicalIndex, await list_search_corpus()))
        _lexical_index = cached
    eligible = set(await list_published_ids(filters))
    return await asyncio.to_thread(cached[1].search, filters.q, eligible)


# --- Semantic retrieval ---


async def embed_texts(texts: list[str]) -> list[list[float]]:
    # ponytail: one client per call. Share one through lifespan if TLS setup hurts p95.
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(
            "https://api.openai.com/v1/embeddings",
            headers={"Authorization": f"Bearer {settings.openai_api_key}"},
            json={"model": EMBEDDING_MODEL, "input": [text[:EMBEDDING_MAX_CHARS] for text in texts]},
        )
    response.raise_for_status()
    return [item["embedding"] for item in sorted(response.json()["data"], key=lambda item: item["index"])]


async def search_semantic(filters: QuestionFilters) -> list[UUID]:
    async with asyncio.timeout(QUERY_EMBEDDING_TIMEOUT):
        [vector] = await embed_texts([filters.q])
    return await rank_by_embedding(filters, vector, EMBEDDING_MODEL, CANDIDATES_PER_RETRIEVER)


async def embed_pending_questions() -> int:
    """Embed every published question that has no vector from the current model."""
    count = 0
    while pending := await list_unembedded_texts(EMBEDDING_MODEL, limit=100):
        vectors = await embed_texts([text for _, text in pending])
        ids = [question_id for question_id, _ in pending]
        await save_embeddings(dict(zip(ids, vectors, strict=True)), EMBEDDING_MODEL)
        count += len(pending)
    return count


async def refresh_embeddings() -> None:
    """Run after a publish commits. Failed questions are picked up by the next run."""
    if settings.openai_api_key is None:
        return
    try:
        await embed_pending_questions()
    except Exception:
        logger.exception("Question embedding failed. The next publish or backfill will retry.")


# --- Reranking ---

_reranker: LateInteractionTextEmbedding | None = None


def load_reranker() -> None:
    """Load ColBERT. The first run downloads about 440 MB."""
    global _reranker
    try:
        _reranker = LateInteractionTextEmbedding(
            "colbert-ir/colbertv2.0", cache_dir=str(Path.home() / ".cache" / "fastembed")
        )
    except Exception:
        logger.exception("ColBERT failed to load. Search will use the fused order.")


def score_texts(model: LateInteractionTextEmbedding, query: str, texts: list[str]) -> list[float]:
    """ColBERT MaxSim: sum each query token's best match among the document tokens."""
    [query_tokens] = model.query_embed(query)
    return [float((query_tokens @ tokens.T).max(axis=1).sum()) for tokens in model.embed(texts)]


async def rerank(query: str, ids: list[UUID]) -> list[UUID]:
    if _reranker is None or not ids:
        return ids
    texts = await get_search_texts(ids)
    shortlist = [question_id for question_id in ids if question_id in texts]
    try:
        async with asyncio.timeout(RERANK_TIMEOUT):
            scores = await asyncio.to_thread(
                score_texts, _reranker, query, [texts[question_id] for question_id in shortlist]
            )
    except Exception:
        logger.warning("ColBERT reranking failed. Using the fused order.", exc_info=True)
        return ids
    by_id = dict(zip(shortlist, scores, strict=True))
    return sorted(shortlist, key=by_id.__getitem__, reverse=True)  # Stable: ties keep fused order.


if __name__ == "__main__":
    if settings.openai_api_key is None:
        raise SystemExit("Set OPENAI_API_KEY before running the backfill.")
    print(f"Embedded {asyncio.run(embed_pending_questions())} questions.")
