"""Hybrid memory retrieval for planner/executor context injection.

The router keeps the current deterministic philosophy: no network calls and no
embedding dependency are required. Optional semantic stores can be plugged in
behind the same small interface later.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from memory.memory_store import MemoryStore


_GENERIC_SUCCESS_PREFIXES = (
    "execution succeeded",
    "completed ",
)
_DEFAULT_GRAPH = object()


@dataclass(frozen=True)
class MemoryQuery:
    """Parsed representation of a user goal for retrieval."""

    goal: str
    keywords: set[str]
    terms: set[str]
    action: str | None = None
    target: str | None = None
    direction: str | None = None
    distance: str | None = None
    pose_name: str | None = None
    error_terms: set[str] = field(default_factory=set)

    @classmethod
    def from_goal(cls, goal: str) -> "MemoryQuery":
        """Build a deterministic query from the raw goal text."""
        normalized = " ".join(goal.lower().strip().split())
        tokens = {
            token.strip(".,:;!?()[]{}\"'")
            for token in normalized.replace("-", " ").split()
            if token.strip(".,:;!?()[]{}\"'")
        }
        keywords = MemoryStore._keywords(normalized)
        action = _first_match(tokens, {"move", "open", "close", "save", "read", "report", "verify", "take", "go"})
        target = _first_match(tokens, {"gripper", "shoulder", "wrist", "elbow", "joint", "pose", "robot", "arm"})
        direction = _first_match(tokens, {"up", "down", "left", "right", "clockwise", "anticlockwise", "counterclockwise"})
        distance = _first_distance(tokens)
        pose_name = _extract_pose_name(normalized)
        error_terms = tokens & {"error", "failed", "failure", "packet", "status", "connection", "sync", "read"}
        return cls(
            goal=goal,
            keywords=keywords,
            terms=tokens | keywords,
            action=action,
            target=target,
            direction=direction,
            distance=distance,
            pose_name=pose_name,
            error_terms=error_terms,
        )


@dataclass(frozen=True)
class RetrievedMemory:
    """One retrievable memory item with enough metadata to audit ranking."""

    text: str
    source: str
    score: float
    reason: str
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def is_generic_success(self) -> bool:
        """Return True for low-value success summaries."""
        lowered = self.text.lower().strip()
        return any(lowered.startswith(prefix) for prefix in _GENERIC_SUCCESS_PREFIXES)


@dataclass(frozen=True)
class MemoryContextPack:
    """Structured retrieval output consumed by planners/executors."""

    query: MemoryQuery
    memories: list[RetrievedMemory]

    def ranked(self) -> list[RetrievedMemory]:
        """Return highest-signal memories first."""
        return sorted(self.memories, key=lambda item: (-item.score, item.source, item.text))

    def to_feedback_list(self, limit: int = 3) -> list[str]:
        """Compress structured memories into the legacy list[str] contract."""
        feedback: list[str] = []
        seen: set[str] = set()
        for item in self.ranked():
            if item.is_generic_success:
                continue
            text = item.text.strip()
            key = _dedupe_key(text)
            if not text or key in seen:
                continue
            seen.add(key)
            feedback.append(text)
            if len(feedback) >= limit:
                break
        return feedback

    def grouped(self, limit_per_group: int = 3) -> dict[str, list[RetrievedMemory]]:
        """Group ranked memories into instruction-friendly buckets."""
        groups: dict[str, list[RetrievedMemory]] = {
            "context": [],
            "do": [],
            "avoid": [],
            "backend_facts": [],
            "verification": [],
            "human": [],
        }
        for item in self.ranked():
            category = str(item.metadata.get("category", "do"))
            if category not in groups:
                category = "do"
            if len(groups[category]) < limit_per_group:
                groups[category].append(item)
        return {key: value for key, value in groups.items() if value}

    def to_instruction_lines(self, limit_per_group: int = 3) -> list[str]:
        """Return grouped memory as concise instruction lines."""
        headings = {
            "do": "Do",
            "avoid": "Avoid",
            "backend_facts": "Backend fact",
            "verification": "Verify",
            "human": "Human note",
            "context": "Context",
        }
        lines: list[str] = []
        for category, items in self.grouped(limit_per_group).items():
            heading = headings.get(category, "Memory")
            for item in items:
                if self._conflicts_with_query(item):
                    continue
                if item.is_generic_success:
                    continue
                text = item.text.strip()
                tools = _metadata_tools(item.metadata)
                category = str(item.metadata.get("category", "do"))
                if (
                    category not in {"context", "human", "avoid"}
                    and tools
                    and not any(tool in text for tool in tools)
                ):
                    text = f"{text} Backend tools: {', '.join(tools)}."
                lines.append(f"{heading}: {text}")
        return lines

    def _conflicts_with_query(self, item: RetrievedMemory) -> bool:
        """Skip stale procedural memories for a different action."""
        text = item.text.lower()
        if self.query.action == "move":
            gripper_terms = {
                "open_gripper",
                "close_gripper",
                "set_gripper_opening",
                "open gripper",
                "close gripper",
            }
            motion_terms = {
                "move_translate",
                "move_to_pose",
                "move_arm_joints",
                "move_to_saved_pose",
            }
            if any(term in text for term in gripper_terms) and not any(
                term in text for term in motion_terms
            ):
                return True
        intent = item.metadata.get("intent")
        if not isinstance(intent, dict):
            return False
        memory_action = intent.get("action")
        if not self.query.action or not memory_action:
            return False
        if memory_action == self.query.action:
            return False
        # Backend facts can still be useful only when they are not action-specific.
        if item.metadata.get("category") == "backend_facts" and not any(
            word in text for word in ("open", "close", "move", "tool", "gripper")
        ):
            return False
        return True


class SemanticMemoryStore(Protocol):
    """Optional semantic retrieval backend."""

    def search(self, query: MemoryQuery, limit: int = 5) -> list[RetrievedMemory]:
        """Return semantically similar memories."""


class MemoryRetrievalRouter:
    """Combine legacy memories, bundles, graph facts, and optional RAG results.

    Pack mode (``memory_packs`` is a list, including empty):
      - Recall only from the selected packs' knowledge (+ bundles if enabled).
      - Empty list → no recall (same effect as disable_memory for injection).
      - Global ``robot_knowledge.json`` and legacy shared state are skipped.

    Legacy mode (``memory_packs is None``):
      - Previous behavior: legacy + optional bundles + default/global graph.

    Bundles are write-only by default (``use_bundles=False``): the collector still
    saves conversation/run bundles, but they are not injected into planner/executor
    context until explicitly enabled.
    """

    def __init__(
        self,
        legacy_store: Any | None = None,
        bundle_store: Any | None = None,
        graph_store: Any = _DEFAULT_GRAPH,
        semantic_store: SemanticMemoryStore | None = None,
        known_joint_names: set[str] | None = None,
        backend: str | None = None,
        memory_packs: list[str] | None = None,
        pack_store: Any | None = None,
        pack_root: str | None = None,
        use_bundles: bool = False,
        use_legacy: bool = True,
        use_graph: bool = True,
    ) -> None:
        self.legacy_store = legacy_store
        self.bundle_store = bundle_store
        self.backend = backend.strip().lower() if isinstance(backend, str) and backend.strip() else None
        self.semantic_store = semantic_store
        self.known_joint_names = {name.lower() for name in known_joint_names or ()}
        self.use_bundles = bool(use_bundles)
        self.use_legacy = bool(use_legacy)
        self.use_graph = bool(use_graph)
        self.memory_packs = (
            [str(item).strip() for item in memory_packs if str(item).strip()]
            if memory_packs is not None
            else None
        )
        self.pack_store = pack_store
        self.pack_graphs: list[Any] = []
        self.pack_bundles: list[Any] = []

        if self.memory_packs is not None:
            # Pack-scoped recall only (empty packs → nothing recalled).
            self.graph_store = None
            self.legacy_store = None
            self.bundle_store = None
            if self.memory_packs:
                store = pack_store
                if store is None:
                    from memory.pack_store import PackStore

                    store = PackStore(pack_root or "memory/packs")
                    self.pack_store = store
                self.pack_graphs, self.pack_bundles = store.load_retrieval_sources(
                    self.memory_packs, backend=self.backend
                )
        else:
            self.graph_store = (
                _default_graph_store(self.backend)
                if graph_store is _DEFAULT_GRAPH
                else graph_store
            )

    def retrieve(self, goal: str, limit: int = 12) -> MemoryContextPack:
        """Return a structured context pack for a goal."""
        query = MemoryQuery.from_goal(goal)
        items: list[RetrievedMemory] = []
        if self.memory_packs is not None:
            if self.use_graph:
                for graph in self.pack_graphs:
                    items.extend(graph.search(query, limit=limit))
            if self.use_bundles:
                for bundle_store in self.pack_bundles:
                    items.extend(self._retrieve_bundles_from(query, bundle_store))
        else:
            if self.use_legacy:
                items.extend(self._retrieve_legacy(query))
            if self.use_bundles:
                items.extend(self._retrieve_bundles(query))
            if self.use_graph and self.graph_store is not None:
                items.extend(self.graph_store.search(query, limit=limit))
        if self.semantic_store is not None:
            items.extend(self.semantic_store.search(query, limit=limit))
        if self.known_joint_names:
            items = [
                item
                for item in items
                if not _is_stale_joint_lesson(item.text, self.known_joint_names)
            ]
        return MemoryContextPack(query=query, memories=_dedupe_ranked(items, limit))

    def recall_feedback(self, goal: str, limit: int = 3) -> list[str]:
        """Compatibility helper for the existing MemoryBackend contract."""
        return self.retrieve(goal, limit=max(limit * 4, 12)).to_feedback_list(limit)

    def _retrieve_legacy(self, query: MemoryQuery) -> list[RetrievedMemory]:
        """Rank compact JSON memories from MemoryStore-like backends."""
        entries = _read_legacy_entries(self.legacy_store)
        items: list[RetrievedMemory] = []
        for recency, entry in enumerate(reversed(entries)):
            goal = str(entry.get("goal", ""))
            feedback = [str(item) for item in entry.get("reviewer_feedback", [])]
            searchable = " ".join([goal, str(entry.get("draft_artifact_type", "")), *feedback])
            content_score = _score_text(query, searchable)
            if content_score <= 0:
                # Recency alone must not admit a topically unrelated memory.
                continue
            base_score = content_score + _recency_bonus(recency)
            if bool(entry.get("approved", False)):
                base_score += 0.5
            for text in feedback:
                score = base_score + _score_text(query, text)
                if _is_generic_success(text):
                    score -= 20
                if score > 0:
                    items.append(
                        RetrievedMemory(
                            text=text,
                            source="legacy",
                            score=score,
                            reason=f"matched legacy goal: {goal}",
                            metadata={
                                "goal": goal,
                                "approved": entry.get("approved"),
                                "category": _category_for_entry(entry),
                                "intent": dict(entry.get("intent", {}) or {}),
                            },
                        )
                    )
            recommended = str(entry.get("recommended_next_instruction", "")).strip()
            if recommended:
                items.append(
                    RetrievedMemory(
                        text=recommended,
                        source="legacy",
                        score=base_score + _score_text(query, recommended) + 4,
                        reason=f"matched legacy retry instruction: {goal}",
                        metadata={
                            "goal": goal,
                            "approved": entry.get("approved"),
                            "category": "do",
                            "intent": dict(entry.get("intent", {}) or {}),
                        },
                    )
                )
        return items

    def _retrieve_bundles(self, query: MemoryQuery) -> list[RetrievedMemory]:
        """Rank richer MemoryBundle records when a BundleStore is configured."""
        return self._retrieve_bundles_from(query, self.bundle_store)

    def _retrieve_bundles_from(
        self, query: MemoryQuery, store: Any
    ) -> list[RetrievedMemory]:
        """Rank bundles from one store (legacy global or a memory pack)."""
        if store is None or not hasattr(store, "iter_index") or not hasattr(store, "read"):
            return []

        rows = list(store.iter_index())
        items: list[RetrievedMemory] = []
        pack_id = getattr(store, "pack_id", None)
        for recency, row in enumerate(reversed(rows)):
            row_text = " ".join(
                [
                    str(row.get("description", "")),
                    " ".join(str(tag) for tag in row.get("tags", [])),
                ]
            )
            row_content = _score_text(query, row_text)
            row_score = row_content + _recency_bonus(recency)
            bundle = store.read(str(row["bundle_id"]))
            for item in _items_from_bundle(query, bundle, row_score, row_content):
                if pack_id or row.get("pack_id"):
                    metadata = dict(item.metadata)
                    metadata["pack_id"] = str(pack_id or row.get("pack_id"))
                    items.append(
                        RetrievedMemory(
                            text=item.text,
                            source=item.source,
                            score=item.score,
                            reason=item.reason,
                            metadata=metadata,
                        )
                    )
                else:
                    items.append(item)
        return items


def _items_from_bundle(
    query: MemoryQuery,
    bundle: Any,
    row_score: float,
    row_content: float = 0.0,
) -> list[RetrievedMemory]:
    """Convert one MemoryBundle into scored retrieval items."""
    items: list[RetrievedMemory] = []
    verdict = bundle.results.get("verdict", {}) if isinstance(bundle.results, dict) else {}
    feedback = [str(item) for item in verdict.get("feedback", [])]
    tool_errors = [str(item) for item in (bundle.results.get("tool_errors", []) or [])]
    human_note = (bundle.human_feedback or {}).get("note")
    lesson = bundle.lesson if isinstance(getattr(bundle, "lesson", None), dict) else {}
    base_text = " ".join(
        [
            str(bundle.description),
            " ".join(bundle.tags),
            str(bundle.context.get("goal", "")),
            " ".join(feedback),
            " ".join(tool_errors),
            str(lesson.get("lesson", "")),
            str(lesson.get("recommended_next_instruction", "")),
            str(human_note or ""),
        ]
    )
    content_score = row_content + _score_text(query, base_text)
    if content_score <= 0:
        # Recency alone must not admit a topically unrelated bundle.
        return []
    base_score = row_score + _score_text(query, base_text)
    if bool(verdict.get("approved", False)):
        base_score += 0.5

    for text in feedback:
        score = base_score + _score_text(query, text)
        if _is_generic_success(text):
            score -= 20
        if score > 0:
            items.append(
                _bundle_item(
                    text,
                    bundle,
                    score,
                    "verifier feedback",
                    _category_for_lesson(lesson, verdict),
                    lesson,
                )
            )

    lesson_text = str(lesson.get("lesson", "")).strip()
    if lesson_text and not _is_generic_success(lesson_text):
        items.append(
            _bundle_item(
                lesson_text,
                bundle,
                base_score + _score_text(query, lesson_text) + 5,
                "structured lesson",
                _category_for_lesson(lesson, verdict),
                lesson,
            )
        )

    recommended = str(lesson.get("recommended_next_instruction", "")).strip()
    if recommended:
        items.append(
            _bundle_item(
                recommended,
                bundle,
                base_score + _score_text(query, recommended) + 4,
                "recommended next instruction",
                "do",
                lesson,
            )
        )

    observations = lesson.get("observations", {}) if isinstance(lesson.get("observations"), dict) else {}
    if observations.get("gripper_mode") == "logical":
        items.append(
            _bundle_item(
                "RoboViewer gripper close/open may be logical-only unless a visual gripper command or object attachment is configured.",
                bundle,
                base_score + 4,
                "backend fact",
                "backend_facts",
                lesson,
            )
        )

    for error in tool_errors:
        score = base_score + _score_text(query, error) + 6
        items.append(
            _bundle_item(
                f"Past tool error: {error}",
                bundle,
                score,
                "similar tool error",
                "avoid",
                lesson,
            )
        )

    if human_note:
        score = base_score + _score_text(query, str(human_note)) + 3
        items.append(
            _bundle_item(
                f"Human note: {human_note}",
                bundle,
                score,
                "human feedback",
                "human",
                lesson,
            )
        )

    return items


def _bundle_item(
    text: str,
    bundle: Any,
    score: float,
    reason: str,
    category: str,
    lesson: dict[str, Any],
) -> RetrievedMemory:
    return RetrievedMemory(
        text=text,
        source="bundle",
        score=score,
        reason=reason,
        metadata={
            "bundle_id": bundle.bundle_id,
            "tags": list(bundle.tags),
            "category": category,
            "intent": dict(lesson.get("intent", {}) or {}),
        },
    )


def _read_legacy_entries(store: Any | None) -> list[dict[str, Any]]:
    if store is None:
        return []
    if hasattr(store, "read_all"):
        return list(store.read_all())
    return []


def _score_text(query: MemoryQuery, text: str) -> float:
    keywords = MemoryStore._keywords(text)
    tokens = {
        token.strip(".,:;!?()[]{}\"'").lower()
        for token in text.replace("-", " ").split()
        if token.strip(".,:;!?()[]{}\"'")
    }
    score = 0.0
    score += 8.0 * len(query.keywords & keywords)
    score += 3.0 * len(query.terms & tokens)
    if query.action and query.action in tokens:
        score += 4.0
    if query.target and query.target in tokens:
        score += 4.0
    if query.direction and query.direction in tokens:
        score += 4.0
    if query.pose_name and query.pose_name in text.lower():
        score += 5.0
    if query.error_terms and query.error_terms & tokens:
        score += 6.0
    return score


def _dedupe_ranked(items: list[RetrievedMemory], limit: int) -> list[RetrievedMemory]:
    ranked = sorted(items, key=lambda item: (-item.score, item.source, item.text))
    deduped: list[RetrievedMemory] = []
    seen: set[str] = set()
    for item in ranked:
        key = _dedupe_key(item.text)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
        if len(deduped) >= limit:
            break
    return deduped


def _dedupe_key(text: str) -> str:
    return " ".join(text.lower().split())


def _metadata_tools(metadata: dict[str, Any]) -> list[str]:
    tools = metadata.get("tools", [])
    if isinstance(tools, str):
        return [tools]
    if isinstance(tools, list):
        return [str(tool) for tool in tools if str(tool).strip()]
    return []


def _recency_bonus(recency: int) -> float:
    return max(0.0, 3.0 - (recency * 0.1))


_UNKNOWN_JOINT_RE = re.compile(r"joint name\(?s?\)?\s*:\s*\[([^\]]*)\]", re.IGNORECASE)


def _is_stale_joint_lesson(text: str, known_joint_names: set[str]) -> bool:
    """True for a lesson about joints the currently configured robot lacks.

    Swapping robot backends changes the joint vocabulary, which makes old
    "unknown joint" errors unactionable noise for the planner.
    """
    match = _UNKNOWN_JOINT_RE.search(text)
    if not match:
        return False
    named = {part.strip(" '\"").lower() for part in match.group(1).split(",")}
    named.discard("")
    return bool(named) and not (named & known_joint_names)


def _category_for_entry(entry: dict[str, Any]) -> str:
    if entry.get("failure_type"):
        return "avoid"
    if entry.get("recommended_next_instruction"):
        return "do"
    return "do" if entry.get("approved") else "avoid"


def _category_for_lesson(lesson: dict[str, Any], verdict: dict[str, Any]) -> str:
    failure_type = lesson.get("failure_type") or verdict.get("failure_type")
    if failure_type in {"missing_required_tool", "observation_only", "state_mismatch"}:
        return "avoid"
    if failure_type:
        return "avoid"
    if lesson.get("outcome") == "logical-only":
        return "backend_facts"
    return "do" if verdict.get("approved") else "avoid"


def _is_generic_success(text: str) -> bool:
    lowered = text.lower().strip()
    return any(lowered.startswith(prefix) for prefix in _GENERIC_SUCCESS_PREFIXES)


def _first_match(tokens: set[str], candidates: set[str]) -> str | None:
    for candidate in sorted(candidates):
        if candidate in tokens:
            return candidate
    return None


def _first_distance(tokens: set[str]) -> str | None:
    for token in sorted(tokens):
        if any(char.isdigit() for char in token) and any(unit in token for unit in ("cm", "mm", "m", "deg", "degree")):
            return token
    return None


def _extract_pose_name(text: str) -> str | None:
    words = text.split()
    for index, word in enumerate(words[:-1]):
        if word in {"pose", "named"}:
            return words[index + 1].strip(".,:;!?()[]{}\"'")
    if "test pose" in text:
        return "test"
    return None


def _default_graph_store(backend: str | None = None) -> Any | None:
    try:
        from memory.knowledge_graph import KnowledgeGraphStore

        return KnowledgeGraphStore.default(backend=backend)
    except (FileNotFoundError, ValueError):
        return None
