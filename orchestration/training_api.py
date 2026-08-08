"""Local HTTP API for RoboViewer memory training sessions.

Run from the taskOrchestration repo root:

    PYTHONPATH=. python3 -m orchestration.training_api --port 8787

Endpoints:
  GET  /health
  GET  /memory/packs
  GET  /memory/skills
  POST /agent/run
  POST /memory/training/sessions
  POST /memory/training/sessions/<id>/steps/<i>/run
  POST /memory/training/sessions/<id>/steps/<i>/feedback
  POST /memory/training/sessions/<id>/finalize
"""

from __future__ import annotations

import argparse
import json
import os
import threading
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from memory.pack_store import PackStore
from memory.pack_synthesizer import synthesize_pack_knowledge
from memory.project_bindings import ProjectPackBindings
from memory.skills_catalog import known_skill_ids, list_skills


APPLICATIONS = ("machine_tending", "palletizing", "custom")
REQUIRED_GOALS = 5


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    """Allow quick restart without waiting for TIME_WAIT on the port."""

    allow_reuse_address = True



class TrainingSessionStore:
    """In-memory training sessions (one process)."""

    def __init__(self, pack_root: str | Path = "memory/packs") -> None:
        self.pack_store = PackStore(pack_root)
        self.bindings = ProjectPackBindings(Path(pack_root) / "project_bindings.json")
        self._sessions: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()
        self._orchestrator = None
        self._orchestrator_lock = threading.Lock()

    def list_packs(self) -> list[dict[str, Any]]:
        return self.pack_store.list_packs()

    def get_project_packs(self, project_id: str) -> list[str]:
        return self.bindings.get(project_id) or []

    def set_project_packs(self, project_id: str, pack_ids: list[str]) -> list[str]:
        if not project_id.strip():
            raise ValueError("project_id is required")
        return self.bindings.set(project_id, pack_ids)

    def create_session(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("pack_name") or "").strip()
        if not name:
            raise ValueError("pack_name is required")
        goals = [str(g).strip() for g in (payload.get("goals") or [])]
        goals = [g for g in goals if g]
        if len(goals) != REQUIRED_GOALS:
            raise ValueError(f"exactly {REQUIRED_GOALS} non-empty goals are required")
        application = str(payload.get("application") or "custom").strip() or "custom"
        if application not in APPLICATIONS:
            application = "custom"
        session_id = uuid.uuid4().hex[:12]
        session = {
            "session_id": session_id,
            "pack_name": name,
            "application": application,
            "hardware": str(payload.get("hardware") or "").strip(),
            "building_description": " ".join(
                str(payload.get("building_description") or "").split()
            ),
            "project_id": (str(payload["project_id"]).strip() if payload.get("project_id") else None),
            "goals": goals,
            "steps": [
                {
                    "index": i,
                    "goal": goal,
                    "status": "pending",
                    "run": None,
                    "feedback": None,
                }
                for i, goal in enumerate(goals)
            ],
            "pack_id": None,
            "finalized": False,
        }
        with self._lock:
            self._sessions[session_id] = session
        return _public_session(session)

    def get_session(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                raise KeyError(f"unknown session: {session_id}")
            return _public_session(session)

    def run_step(self, session_id: str, step_index: int) -> dict[str, Any]:
        with self._lock:
            session = self._require_session(session_id)
            if session["finalized"]:
                raise ValueError("session already finalized")
            step = self._require_step(session, step_index)
            goal = step["goal"]

        result = self._run_goal(goal)
        draft = result.get("draft", {}) or {}
        review = result.get("review", {}) or {}
        actual_tools = list(draft.get("actual_tools") or [])
        if not actual_tools:
            actual_tools = [
                str(call.get("name"))
                for call in (draft.get("tool_calls") or [])
                if call.get("name")
            ]
        # Preserve call order uniqueness for display, but keep full ordered names
        ordered_tools = [
            str(call.get("name"))
            for call in (draft.get("tool_calls") or [])
            if call.get("name")
        ]
        run_payload = {
            "goal": goal,
            "approved": bool(review.get("approved", False)),
            "attempts": int(result.get("attempts", 1) or 1),
            "actual_tools": actual_tools,
            "ordered_tools": ordered_tools or list(actual_tools),
            "tool_calls": draft.get("tool_calls") or [],
            "tool_results": draft.get("tool_results") or [],
            "tool_errors": draft.get("tool_errors") or [],
            "summary": _final_summary(draft, review),
            "memory_disabled": bool(result.get("memory_disabled", True)),
        }
        with self._lock:
            session = self._require_session(session_id)
            step = self._require_step(session, step_index)
            step["status"] = "ran"
            step["run"] = run_payload
            step["feedback"] = None
            return {"session": _public_session(session), "run": run_payload}

    def submit_feedback(
        self, session_id: str, step_index: int, payload: dict[str, Any]
    ) -> dict[str, Any]:
        outcome = str(payload.get("outcome") or "").strip().lower()
        if outcome not in {"yes", "partial", "no"}:
            raise ValueError("outcome must be yes|partial|no")
        tools_correct = payload.get("tools_correct")
        if not isinstance(tools_correct, bool):
            # Accept string forms from JSON
            if str(tools_correct).strip().lower() in {"true", "correct", "yes"}:
                tools_correct = True
            elif str(tools_correct).strip().lower() in {"false", "incorrect", "no"}:
                tools_correct = False
            else:
                raise ValueError("tools_correct must be boolean")
        response_accuracy = str(payload.get("response_accuracy") or "").strip().lower()
        if response_accuracy not in {"accurate", "semi", "wrong"}:
            raise ValueError("response_accuracy must be accurate|semi|wrong")

        with self._lock:
            session = self._require_session(session_id)
            if session["finalized"]:
                raise ValueError("session already finalized")
            step = self._require_step(session, step_index)
            if step.get("run") is None:
                raise ValueError("run the step before submitting feedback")
            actual = list(step["run"].get("ordered_tools") or step["run"].get("actual_tools") or [])

        preferred = _clean_preferred(payload.get("preferred_tools"), known_skill_ids())
        if tools_correct:
            preferred = list(actual)
        elif not preferred:
            raise ValueError(
                "preferred_tools (ordered skill ids) required when tools_correct is false"
            )

        feedback = {
            "outcome": outcome,
            "tools_correct": tools_correct,
            "response_accuracy": response_accuracy,
            "preferred_tools": preferred,
            "actual_tools": actual,
        }
        with self._lock:
            session = self._require_session(session_id)
            step = self._require_step(session, step_index)
            step["feedback"] = feedback
            step["status"] = "labeled"
            return {"session": _public_session(session), "feedback": feedback}

    def finalize(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            session = self._require_session(session_id)
            if session["finalized"]:
                return {
                    "session": _public_session(session),
                    "pack_id": session["pack_id"],
                }
            for step in session["steps"]:
                if step.get("feedback") is None:
                    raise ValueError(
                        f"step {step['index']} is missing feedback "
                        f"(status={step.get('status')})"
                    )
            steps_payload = []
            for step in session["steps"]:
                fb = step["feedback"]
                steps_payload.append(
                    {
                        "goal": step["goal"],
                        "actual_tools": fb.get("actual_tools") or [],
                        "preferred_tools": fb.get("preferred_tools") or [],
                        "tools_correct": bool(fb.get("tools_correct")),
                        "outcome": fb.get("outcome"),
                        "response_accuracy": fb.get("response_accuracy"),
                    }
                )
            pack_id = self.pack_store.allocate_pack_id(session["pack_name"])
            knowledge = synthesize_pack_knowledge(
                steps_payload,
                application=session["application"],
                pack_id=pack_id,
                pack_name=session["pack_name"],
                building_description=session.get("building_description") or "",
                goals=list(session["goals"]),
            )
            manifest = self.pack_store.create_pack(
                name=session["pack_name"],
                application=session["application"],
                hardware=session.get("hardware") or "",
                goals=list(session["goals"]),
                project_id=session.get("project_id"),
                pack_id=pack_id,
                knowledge=knowledge,
                building_description=session.get("building_description") or "",
            )
            session["pack_id"] = manifest.pack_id
            session["finalized"] = True
            # Auto-bind to project when present
            if session.get("project_id"):
                current = self.bindings.get(session["project_id"]) or []
                if manifest.pack_id not in current:
                    self.bindings.set(session["project_id"], [*current, manifest.pack_id])
            return {
                "session": _public_session(session),
                "pack_id": manifest.pack_id,
                "manifest": manifest.to_dict(),
                "knowledge_records": len(knowledge.get("records") or []),
            }

    def _require_session(self, session_id: str) -> dict[str, Any]:
        session = self._sessions.get(session_id)
        if session is None:
            raise KeyError(f"unknown session: {session_id}")
        return session

    def _require_step(self, session: dict[str, Any], step_index: int) -> dict[str, Any]:
        if step_index < 0 or step_index >= len(session["steps"]):
            raise ValueError(f"step index out of range: {step_index}")
        return session["steps"][step_index]

    def _run_goal(self, goal: str) -> dict[str, Any]:
        """Execute one goal with memory disabled (training baseline)."""
        return self.run_goal_with_packs(goal, pack_ids=[], disable_memory=True)

    def run_goal_with_packs(
        self,
        goal: str,
        *,
        pack_ids: list[str] | None = None,
        disable_memory: bool = False,
    ) -> dict[str, Any]:
        """Run a single goal, optionally recalling from selected memory packs.

        ``pack_ids=[]`` (and not disable_memory) means pack-mode with no recall.
        ``pack_ids=None`` with disable_memory=False would be legacy global memory;
        for the UI we always pass an explicit list (possibly empty).
        """
        if not os.environ.get("OPENAI_API_KEY"):
            raise ValueError(
                "OPENAI_API_KEY is not set in the training_api process. "
                "Export it in the same terminal before starting the API."
            )
        cleaned_goal = str(goal or "").strip()
        if not cleaned_goal:
            raise ValueError("goal is required")

        resolved_packs: list[str] | None
        if disable_memory:
            resolved_packs = []
        else:
            resolved_packs = [
                str(item).strip() for item in (pack_ids or []) if str(item).strip()
            ]

        from orchestration.robot_swarm import RobotSwarmOrchestrator

        with self._orchestrator_lock:
            # Always build a fresh orchestrator for pack selection so recall
            # sources match this request (training uses a cached no-memory one).
            if disable_memory and self._orchestrator is not None:
                orch = self._orchestrator
            else:
                orch = RobotSwarmOrchestrator(
                    disable_memory=disable_memory,
                    memory_packs=resolved_packs if not disable_memory else [],
                    feedback="noop",
                )
                try:
                    orch.structured_logger.logger.disabled = True
                except Exception:
                    pass
                if disable_memory:
                    self._orchestrator = orch
            try:
                return orch.run(cleaned_goal)
            except Exception as exc:
                message = str(exc)
                lowered = message.lower()
                if (
                    "name resolution" in lowered
                    or "connection error" in lowered
                    or "connecterror" in lowered
                    or "apiconnectionerror" in type(exc).__name__.lower()
                ):
                    raise ValueError(
                        "Cannot reach the OpenAI API from this machine "
                        f"({type(exc).__name__}: {message}). "
                        "Check internet/DNS/VPN, then retry Run agent."
                    ) from exc
                raise
            finally:
                # Disconnect pack-scoped orchestrators; keep training cache.
                if not disable_memory and orch is not self._orchestrator:
                    service = getattr(orch, "service", None)
                    if service is not None and hasattr(service, "disconnect"):
                        try:
                            service.disconnect()
                        except Exception:
                            pass

    def run_agent_goal(self, payload: dict[str, Any]) -> dict[str, Any]:
        """UI entrypoint: run one goal with optional pack selection."""
        goal = str(payload.get("goal") or "").strip()
        pack_ids_raw = payload.get("pack_ids")
        if pack_ids_raw is None:
            pack_ids: list[str] = []
        elif not isinstance(pack_ids_raw, list):
            raise ValueError("pack_ids must be a list")
        else:
            pack_ids = [str(item).strip() for item in pack_ids_raw if str(item).strip()]

        result = self.run_goal_with_packs(
            goal, pack_ids=pack_ids, disable_memory=False
        )
        draft = result.get("draft", {}) or {}
        review = result.get("review", {}) or {}
        actual_tools = list(draft.get("actual_tools") or [])
        if not actual_tools:
            actual_tools = [
                str(call.get("name"))
                for call in (draft.get("tool_calls") or [])
                if call.get("name")
            ]
        ordered_tools = [
            str(call.get("name"))
            for call in (draft.get("tool_calls") or [])
            if call.get("name")
        ]
        recalled = []
        for event in result.get("event_log", []) or []:
            if (
                event.get("actor") == "MemoryAgent"
                and event.get("action") == "recalled_feedback"
            ):
                recalled = list(event.get("details", {}).get("feedback") or [])
                break
        return {
            "goal": goal,
            "pack_ids": pack_ids,
            "approved": bool(review.get("approved", False)),
            "attempts": int(result.get("attempts", 1) or 1),
            "actual_tools": actual_tools,
            "ordered_tools": ordered_tools or list(actual_tools),
            "tool_calls": draft.get("tool_calls") or [],
            "tool_results": draft.get("tool_results") or [],
            "tool_errors": draft.get("tool_errors") or [],
            "recalled_memories": recalled,
            "final_response": str(draft.get("final_response") or "").strip()
            or _final_summary(draft, review),
            "summary": _final_summary(draft, review),
            "memory_disabled": bool(result.get("memory_disabled", False)),
        }

    def shutdown(self) -> None:
        with self._orchestrator_lock:
            orch = self._orchestrator
            self._orchestrator = None
        if orch is not None:
            service = getattr(orch, "service", None)
            if service is not None and hasattr(service, "disconnect"):
                try:
                    service.disconnect()
                except Exception:
                    pass


def _public_session(session: dict[str, Any]) -> dict[str, Any]:
    return {
        "session_id": session["session_id"],
        "pack_name": session["pack_name"],
        "application": session["application"],
        "hardware": session.get("hardware") or "",
        "building_description": session.get("building_description") or "",
        "project_id": session.get("project_id"),
        "goals": list(session["goals"]),
        "steps": [
            {
                "index": step["index"],
                "goal": step["goal"],
                "status": step["status"],
                "run": step.get("run"),
                "feedback": step.get("feedback"),
            }
            for step in session["steps"]
        ],
        "pack_id": session.get("pack_id"),
        "finalized": bool(session.get("finalized")),
    }


def _final_summary(draft: dict[str, Any], review: dict[str, Any]) -> str:
    final_response = str(draft.get("final_response") or "").strip()
    if final_response:
        return final_response
    if not review.get("approved", False):
        feedback = [str(item) for item in review.get("feedback", []) if str(item).strip()]
        return " ".join(feedback) if feedback else "Verifier rejected the run."
    for section in draft.get("sections") or []:
        if section.get("title") in {"Final Response", "Final Summary"}:
            content = str(section.get("content") or "").strip()
            if content and content != "(none)":
                return content
    return "Run completed."

def _clean_preferred(values: Any, allowed: set[str]) -> list[str]:
    tools: list[str] = []
    for item in values if isinstance(values, list) else []:
        name = str(item).strip()
        if not name:
            continue
        if name not in allowed:
            raise ValueError(f"unknown skill id: {name}")
        tools.append(name)
    return tools


class TrainingAPIHandler(BaseHTTPRequestHandler):
    store: TrainingSessionStore

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        print(f"[training_api] {self.address_string()} - {format % args}")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path.rstrip("/") or "/"
        try:
            if path == "/health":
                return self._json(200, {"ok": True})
            if path == "/memory/packs":
                return self._json(200, {"packs": self.store.list_packs()})
            if path == "/memory/skills":
                return self._json(200, {"skills": list_skills()})
            if path.startswith("/projects/") and path.endswith("/memory-packs"):
                project_id = path.split("/")[2]
                return self._json(
                    200,
                    {
                        "project_id": project_id,
                        "pack_ids": self.store.get_project_packs(project_id),
                    },
                )
            if path.startswith("/memory/training/sessions/"):
                session_id = path.split("/")[-1]
                return self._json(200, self.store.get_session(session_id))
            return self._json(404, {"error": "not found"})
        except KeyError as exc:
            return self._json(404, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return self._json(500, {"error": str(exc)})

    def do_PUT(self) -> None:  # noqa: N802
        path = urlparse(self.path).path.rstrip("/") or "/"
        try:
            body = self._read_json()
            if path.startswith("/projects/") and path.endswith("/memory-packs"):
                project_id = path.split("/")[2]
                pack_ids = body.get("pack_ids") or []
                if not isinstance(pack_ids, list):
                    raise ValueError("pack_ids must be a list")
                saved = self.store.set_project_packs(project_id, [str(x) for x in pack_ids])
                return self._json(200, {"project_id": project_id, "pack_ids": saved})
            return self._json(404, {"error": "not found"})
        except ValueError as exc:
            return self._json(400, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return self._json(500, {"error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path.rstrip("/") or "/"
        try:
            body = self._read_json()
            if path == "/memory/training/sessions":
                return self._json(201, self.store.create_session(body))
            if path == "/agent/run":
                return self._json(200, self.store.run_agent_goal(body))
            parts = [p for p in path.split("/") if p]
            if (
                len(parts) == 7
                and parts[:3] == ["memory", "training", "sessions"]
                and parts[4] == "steps"
                and parts[6] == "run"
            ):
                session_id = parts[3]
                step_index = int(parts[5])
                return self._json(200, self.store.run_step(session_id, step_index))
            if (
                len(parts) == 7
                and parts[:3] == ["memory", "training", "sessions"]
                and parts[4] == "steps"
                and parts[6] == "feedback"
            ):
                session_id = parts[3]
                step_index = int(parts[5])
                return self._json(
                    200, self.store.submit_feedback(session_id, step_index, body)
                )
            if (
                len(parts) == 5
                and parts[:3] == ["memory", "training", "sessions"]
                and parts[4] == "finalize"
            ):
                return self._json(200, self.store.finalize(parts[3]))
            return self._json(404, {"error": "not found"})
        except KeyError as exc:
            return self._json(404, {"error": str(exc)})
        except ValueError as exc:
            return self._json(400, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return self._json(500, {"error": str(exc)})

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    parser = argparse.ArgumentParser(description="Memory training HTTP API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument(
        "--port",
        type=int,
        default=8787,
        help=(
            "HTTP port (default 8787). Avoid RoboViewer bridges: "
            "8765 ik, 8766 scene, 8768 node, 8769 reach, 8770 local."
        ),
    )
    parser.add_argument("--pack-root", default="memory/packs")
    args = parser.parse_args()

    store = TrainingSessionStore(pack_root=args.pack_root)

    class Handler(TrainingAPIHandler):
        pass

    Handler.store = store
    server = ReusableThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Memory training API on http://{args.host}:{args.port}")
    if not os.environ.get("OPENAI_API_KEY"):
        print(
            "WARNING: OPENAI_API_KEY is not set. "
            "Run agent will fail until you export it in this terminal."
        )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down…")
    finally:
        store.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
