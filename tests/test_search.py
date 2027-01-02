"""Run with `uv run python -m unittest`."""

from unittest import TestCase
from uuid import UUID

from src.service.question.search import LexicalIndex, fuse

A, B, C = (UUID(int=number) for number in (1, 2, 3))


class SearchTests(TestCase):
    def test_fusion_deduplicates_and_breaks_ties_by_id(self):
        self.assertEqual(fuse([B, C], [C, A]), [C, B, A])
        self.assertEqual(fuse([B], [A]), [A, B])
        self.assertEqual(fuse([], []), [])

    def test_lexical_search_stems_and_respects_eligibility(self):
        index = LexicalIndex([(A, "Rotate an array"), (B, "Reverse a linked list"), (C, "Merge arrays")])
        self.assertEqual(set(index.search("arrays", {A, B, C})), {A, C})
        self.assertEqual(index.search("arrays", {B, C}), [C])

    def test_lexical_search_without_matches(self):
        index = LexicalIndex([(A, "Rotate an array")])
        for query in ("zebra", "the", "?"):
            self.assertEqual(index.search(query, {A}), [])
        self.assertEqual(LexicalIndex([]).search("array", set()), [])
        self.assertEqual(LexicalIndex([(A, "?")]).search("array", {A}), [])
        self.assertEqual(LexicalIndex([(A, "?"), (B, "array")]).search("array", {A, B}), [B])
