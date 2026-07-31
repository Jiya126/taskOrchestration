"""Optional semantic memory retrieval extension point.

This module intentionally ships without a vector dependency. Production or
research variants can implement the same ``search(query, limit)`` shape with
FAISS, Chroma, LanceDB, SQLite vector extensions, or pgvector.
"""

from __future__ import annotations

from dataclasses import dataclass

from memory.retrieval import MemoryQuery, RetrievedMemory


@dataclass(frozen=True)
class DisabledVectorStore:
    """No-op vector store used when semantic RAG is not configured."""

    reason: str = "semantic retrieval disabled"

    def search(self, query: MemoryQuery, limit: int = 5) -> list[RetrievedMemory]:
        """Return no results while preserving the pluggable interface."""
        return []
