"""Named memory packs for hardware/application-scoped recall.

Layout:
    memory/packs/<pack_id>/
      manifest.json
      knowledge.json
      bundles/          # BundleStore root
      index.json        # optional pack-level index (mirrors bundles/index)
"""

from __future__ import annotations

import json
import re
import tempfile
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from memory.bundle_store import BundleStore
from memory.knowledge_graph import KnowledgeGraphStore


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", name.strip().lower()).strip("-")
    return slug or "pack"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class PackManifest:
    """Metadata for one memory pack."""

    pack_id: str
    name: str
    application: str = "custom"
    hardware: str = ""
    created_at: str = ""
    source: str = "training_v1"
    goals: list[str] = field(default_factory=list)
    project_id: str | None = None
    building_description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PackManifest":
        return cls(
            pack_id=str(data["pack_id"]),
            name=str(data.get("name") or data["pack_id"]),
            application=str(data.get("application") or "custom"),
            hardware=str(data.get("hardware") or ""),
            created_at=str(data.get("created_at") or ""),
            source=str(data.get("source") or "training_v1"),
            goals=[str(g) for g in data.get("goals", []) or []],
            project_id=(str(data["project_id"]) if data.get("project_id") else None),
            building_description=str(data.get("building_description") or ""),
        )


class PackStore:
    """Create, list, and load named memory packs on disk."""

    def __init__(self, root: str | Path = "memory/packs") -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def list_packs(self) -> list[dict[str, Any]]:
        """Return summary dicts for every pack under the root."""
        rows: list[dict[str, Any]] = []
        with self._lock:
            for path in sorted(self.root.iterdir()):
                if not path.is_dir():
                    continue
                manifest_path = path / "manifest.json"
                if not manifest_path.exists():
                    continue
                try:
                    manifest = PackManifest.from_dict(
                        json.loads(manifest_path.read_text(encoding="utf-8"))
                    )
                except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
                    continue
                rows.append(
                    {
                        "pack_id": manifest.pack_id,
                        "name": manifest.name,
                        "application": manifest.application,
                        "hardware": manifest.hardware,
                        "created_at": manifest.created_at,
                        "goals": list(manifest.goals),
                        "project_id": manifest.project_id,
                        "building_description": manifest.building_description,
                    }
                )
        return rows

    def pack_dir(self, pack_id: str) -> Path:
        return self.root / pack_id

    def exists(self, pack_id: str) -> bool:
        return (self.pack_dir(pack_id) / "manifest.json").is_file()

    def read_manifest(self, pack_id: str) -> PackManifest:
        raw = (self.pack_dir(pack_id) / "manifest.json").read_text(encoding="utf-8")
        return PackManifest.from_dict(json.loads(raw))

    def allocate_pack_id(self, name: str) -> str:
        """Return a unique pack id derived from ``name``."""
        base = _slugify(name)
        candidate = base
        index = 2
        while self.exists(candidate):
            candidate = f"{base}-{index}"
            index += 1
        return candidate

    def create_pack(
        self,
        *,
        name: str,
        application: str = "custom",
        hardware: str = "",
        goals: list[str] | None = None,
        project_id: str | None = None,
        pack_id: str | None = None,
        knowledge: dict[str, Any] | None = None,
        building_description: str = "",
    ) -> PackManifest:
        """Create a pack directory with empty/default knowledge and bundles."""
        with self._lock:
            resolved_id = pack_id or self.allocate_pack_id(name)
            if self.exists(resolved_id):
                raise ValueError(f"Pack already exists: {resolved_id}")
            directory = self.pack_dir(resolved_id)
            directory.mkdir(parents=True, exist_ok=False)
            (directory / "bundles").mkdir(parents=True, exist_ok=True)
            manifest = PackManifest(
                pack_id=resolved_id,
                name=name.strip() or resolved_id,
                application=application.strip() or "custom",
                hardware=hardware.strip(),
                created_at=_utc_now(),
                goals=[str(g).strip() for g in (goals or []) if str(g).strip()],
                project_id=project_id,
                building_description=" ".join(str(building_description or "").split()),
            )
            self._atomic_write_json(directory / "manifest.json", manifest.to_dict())
            self._atomic_write_json(
                directory / "knowledge.json",
                knowledge if knowledge is not None else {"records": []},
            )
            self._atomic_write_json(directory / "bundles" / "index.json", [])
            return manifest

    def write_knowledge(self, pack_id: str, knowledge: dict[str, Any]) -> None:
        """Overwrite knowledge.json for an existing pack."""
        path = self.pack_dir(pack_id) / "knowledge.json"
        if not path.parent.is_dir():
            raise FileNotFoundError(f"Unknown pack: {pack_id}")
        with self._lock:
            self._atomic_write_json(path, knowledge)

    def write_manifest(self, manifest: PackManifest) -> None:
        path = self.pack_dir(manifest.pack_id) / "manifest.json"
        with self._lock:
            self._atomic_write_json(path, manifest.to_dict())

    def load_graph_store(
        self, pack_id: str, *, backend: str | None = None
    ) -> KnowledgeGraphStore | None:
        """Load a pack's knowledge.json as a KnowledgeGraphStore."""
        path = self.pack_dir(pack_id) / "knowledge.json"
        if not path.is_file():
            return None
        return KnowledgeGraphStore(path, backend=backend)

    def load_bundle_store(self, pack_id: str) -> BundleStore | None:
        """Load a pack's bundle directory."""
        path = self.pack_dir(pack_id) / "bundles"
        if not path.is_dir():
            return None
        return BundleStore(path)

    def load_retrieval_sources(
        self, pack_ids: list[str], *, backend: str | None = None
    ) -> tuple[list[KnowledgeGraphStore], list[BundleStore]]:
        """Resolve selected packs into graph + bundle stores."""
        graphs: list[KnowledgeGraphStore] = []
        bundles: list[BundleStore] = []
        for pack_id in pack_ids:
            if not self.exists(pack_id):
                continue
            self._ensure_context_record(pack_id)
            graph = self.load_graph_store(pack_id, backend=backend)
            if graph is not None:
                graphs.append(_PackTaggedGraph(graph, pack_id))
            bundle = self.load_bundle_store(pack_id)
            if bundle is not None:
                bundles.append(_PackTaggedBundleStore(bundle, pack_id))
        return graphs, bundles

    def _ensure_context_record(self, pack_id: str) -> None:
        """Backfill always-on context from manifest for older packs."""
        from memory.pack_synthesizer import synthesize_pack_knowledge

        try:
            manifest = self.read_manifest(pack_id)
            path = self.pack_dir(pack_id) / "knowledge.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            records = data.get("records") if isinstance(data, dict) else None
            if not isinstance(records, list):
                return
            has_context = any(
                isinstance(rec, dict)
                and (
                    rec.get("kind") == "context"
                    or (rec.get("metadata") or {}).get("category") == "context"
                )
                for rec in records
            )
            if has_context:
                return
            synthesized = synthesize_pack_knowledge(
                [],
                application=manifest.application,
                pack_id=manifest.pack_id,
                pack_name=manifest.name,
                building_description=manifest.building_description,
                goals=manifest.goals,
            )
            context_records = synthesized.get("records") or []
            if not context_records:
                return
            data["records"] = list(context_records) + list(records)
            self.write_knowledge(pack_id, data)
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            return

    @staticmethod
    def _atomic_write_json(path: Path, payload: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=str(path.parent), delete=False
        ) as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write("\n")
            tmp_name = handle.name
        Path(tmp_name).replace(path)


class _PackTaggedGraph:
    """Wrap KnowledgeGraphStore.search to stamp pack_id on metadata."""

    def __init__(self, store: KnowledgeGraphStore, pack_id: str) -> None:
        self._store = store
        self.pack_id = pack_id

    def search(self, query, limit: int = 8):
        from memory.retrieval import RetrievedMemory

        items = list(self._store.search(query, limit=limit))
        # Always inject pack context (application / what user is building).
        seen_texts = {item.text for item in items}
        for record in getattr(self._store, "records", []) or []:
            kind = getattr(record, "kind", "")
            metadata = dict(getattr(record, "metadata", {}) or {})
            if kind != "context" and metadata.get("category") != "context":
                continue
            if not self._store._supports_backend(record):
                continue
            for fact in self._store._facts_for_backend(record):
                if fact in seen_texts:
                    continue
                seen_texts.add(fact)
                items.append(
                    RetrievedMemory(
                        text=fact,
                        source=f"graph:{kind or 'context'}",
                        score=100.0,
                        reason=f"always-on pack context {record.record_id}",
                        metadata={
                            "record_id": record.record_id,
                            "kind": kind,
                            "tools": [],
                            **metadata,
                            "pack_id": self.pack_id,
                            "category": "context",
                        },
                    )
                )
        tagged = []
        for item in items:
            metadata = dict(item.metadata)
            metadata["pack_id"] = self.pack_id
            tagged.append(
                RetrievedMemory(
                    text=item.text,
                    source=item.source,
                    score=item.score,
                    reason=item.reason,
                    metadata=metadata,
                )
            )
        return tagged[: max(limit + 4, len(tagged))]

class _PackTaggedBundleStore:
    """Thin proxy that stamps pack_id when bundles are read into retrieval."""

    def __init__(self, store: BundleStore, pack_id: str) -> None:
        self._store = store
        self.pack_id = pack_id

    def iter_index(self):
        for row in self._store.iter_index():
            enriched = dict(row)
            enriched["pack_id"] = self.pack_id
            yield enriched

    def read(self, bundle_id: str):
        return self._store.read(bundle_id)

    def write(self, bundle):
        return self._store.write(bundle)
