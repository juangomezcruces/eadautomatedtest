"""Run one Managed Agents session per country brief and download its result.

Each session gets three files mounted under /mnt/session/uploads/ (the brief,
the result schema and the checker script), starts work on a
`user.define_outcome` sent in `initial_events`, and writes its deliverables to
/mnt/session/outputs/. This module follows the session's event stream until the
work is done, answers the tool calls that wait for approval with a fixed
unattended policy, and downloads the outputs.
"""

from __future__ import annotations

import datetime as dt
import json
import posixpath
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

import anthropic

from . import container_check, rubric
from .normalize import slug
from .schema import result_json_schema

BETA = "managed-agents-2026-04-01"
TRACE_URL = "https://platform.claude.com/workspaces/default/agents/sessions/{session_id}"
COLLECTOR_AGENT_FILE = "eap-country-collector/agent.md"
COLLECTOR_ENV_FILE = "eap-country-collector/environment.yaml"
UPLOAD_TTL_SECONDS = 14 * 24 * 3600

READ_ONLY_TOOLS = {"read", "glob", "grep", "web_search", "web_fetch"}
WRITE_TOOLS = {"write", "edit"}
WRITABLE_PREFIXES = ("/mnt/session/outputs/", "/workspace/")  # checked after normpath
CHECKER_COMMAND = "python3 /mnt/session/uploads/check_result.py"


# --------------------------------------------------------------------------- config


@dataclass
class AgentIds:
    agent_id: str
    environment_id: str
    agent_version: int | None = None


def load_agent_ids(lock_path: str | Path | None = None, *, agent_id: str | None = None,
                   environment_id: str | None = None, agent_version: int | None = None) -> AgentIds:
    """IDs from explicit values, else from claude-lock.json written by `ant apply`."""
    if not (agent_id and environment_id):
        path = Path(lock_path or "claude-lock.json")
        if not path.exists():
            raise FileNotFoundError(
                f"{path} not found. Run `ant apply` on the agent files first, or pass --agent-id and "
                "--environment-id (or set EAP_AGENT_ID and EAP_ENVIRONMENT_ID)."
            )
        resources = json.loads(path.read_text(encoding="utf-8")).get("resources", {})

        def find(suffix: str) -> str | None:
            for key, value in resources.items():
                if key.replace("\\", "/").endswith(suffix) and isinstance(value, dict):
                    return value.get("id")
            return None

        agent_id = agent_id or find(COLLECTOR_AGENT_FILE)
        environment_id = environment_id or find(COLLECTOR_ENV_FILE)
        if not agent_id or not environment_id:
            raise KeyError(f"{path} has no entry for {COLLECTOR_AGENT_FILE} and {COLLECTOR_ENV_FILE}")
    return AgentIds(agent_id, environment_id, agent_version)


@dataclass
class RunOptions:
    budget_base_usd: float = 2.0  # per session
    budget_per_series_usd: float = 0.75
    budget_cap_usd: float = 40.0
    budget_usd: float | None = None  # flat budget per session; overrides the three above
    max_iterations: int = 3
    deadline_minutes: float = 180.0  # then the agent is asked to wrap up
    grace_minutes: float = 20.0  # then the session is interrupted
    max_reconnects: int = 200
    async_tools: bool = True
    verbose: bool = False

    def budget_cents(self, n_series: int) -> int:
        usd = self.budget_usd if self.budget_usd is not None else min(
            self.budget_cap_usd, self.budget_base_usd + self.budget_per_series_usd * n_series)
        return max(100, int(round(usd * 100)))


@dataclass
class SessionResult:
    country: str
    session_id: str | None = None
    trace_url: str | None = None
    status: str = "not_started"  # completed | budget_reached | deadline | failed | terminated | refusal | error
    stop_reason: str | None = None
    outcome_results: list[dict] = field(default_factory=list)
    list_cost: str | None = None  # e.g. "12.34 USD"
    budget_cents: int | None = None
    async_tools: bool | None = None
    files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    started_at: str | None = None
    finished_at: str | None = None

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


# --------------------------------------------------------------------------- approval policy


def decide_confirmation(event: Any) -> tuple[str, str | None]:
    """Unattended answer to a tool call the server held for approval: (allow|deny, deny_message)."""
    name = getattr(event, "name", "") or ""
    tool_input = getattr(event, "input", None) or {}
    if getattr(event, "type", "") != "agent.tool_use":
        return "deny", "This run is unattended and allows only the built-in tools."
    if name in READ_ONLY_TOOLS:
        return "allow", None
    if name in WRITE_TOOLS:
        paths = [v for k, v in (tool_input.items() if isinstance(tool_input, dict) else [])
                 if "path" in k.lower() and isinstance(v, str)]
        if paths and all(posixpath.normpath(p).startswith(WRITABLE_PREFIXES) for p in paths):
            return "allow", None
        return "deny", "Write only under /mnt/session/outputs/ or /workspace/."
    if name == "bash":
        command = str(tool_input.get("command", "")).strip() if isinstance(tool_input, dict) else ""
        if command.startswith(CHECKER_COMMAND) and not any(ch in command for ch in ";|&`$><\n"):
            return "allow", None
        return "deny", ("This run is unattended and this command was not approved. Use the read, write and web "
                        "tools instead, and run only the result checker in bash.")
    return "deny", "This run is unattended; that tool was not approved."


# --------------------------------------------------------------------------- uploads


class Uploads:
    """Files shared by every session of a batch (schema, checker), uploaded once."""

    def __init__(self, client: anthropic.Anthropic):
        self.client = client
        self._lock = threading.Lock()
        self._shared: dict[str, str] = {}

    def upload_bytes(self, name: str, data: bytes, mime: str) -> str:
        meta = self.client.files.upload(file=(name, data, mime), expires_in_seconds=UPLOAD_TTL_SECONDS)
        return meta.id

    def shared(self) -> dict[str, str]:
        with self._lock:
            if not self._shared:
                schema = json.dumps(result_json_schema(), ensure_ascii=False, indent=2).encode("utf-8")
                checker = Path(container_check.__file__).read_bytes()
                self._shared = {
                    "/result.schema.json": self.upload_bytes("result.schema.json", schema, "application/json"),
                    "/check_result.py": self.upload_bytes("check_result.py", checker, "text/x-python"),
                }
            return dict(self._shared)


# --------------------------------------------------------------------------- one session


class CountrySession:
    def __init__(self, client: anthropic.Anthropic, ids: AgentIds, opts: RunOptions, uploads: Uploads,
                 out_dir: Path, log: Callable[[str], None] = print):
        self.client = client
        self.ids = ids
        self.opts = opts
        self.uploads = uploads
        self.out_dir = Path(out_dir)
        self.log = log
        # stream state
        self.seen: set[str] = set()
        self.confirmed: set[str] = set()
        self.pending_asks: dict[str, Any] = {}
        self.open_runs: set[str] = set()
        self.wrap_up_sent = False
        self.interrupted = False

    # -- create

    def _create(self, brief: dict, brief_file_id: str, res: SessionResult) -> str:
        shared = self.uploads.shared()
        resources = [{"type": "file", "file_id": brief_file_id, "mount_path": "/brief.json"}]
        resources += [{"type": "file", "file_id": fid, "mount_path": path} for path, fid in shared.items()]
        agent: Any = self.ids.agent_id
        if self.ids.agent_version is not None:
            agent = {"type": "agent", "id": self.ids.agent_id, "version": self.ids.agent_version}
        res.budget_cents = self.opts.budget_cents(len(brief.get("series", [])))
        kwargs: dict[str, Any] = dict(
            agent=agent,
            environment_id=self.ids.environment_id,
            title=f"EAP {brief['country']} {brief['as_of']}",
            metadata={"project": "eap", "country": brief["country"][:500], "as_of": brief["as_of"]},
            resources=resources,
            budget={"type": "limit", "max_list_cost": {"amount": str(res.budget_cents), "currency": "USD"}},
            initial_events=[{
                "type": "user.define_outcome",
                "description": rubric.OUTCOME_DESCRIPTION,
                "rubric": {"type": "text", "content": rubric.RUBRIC},
                "max_iterations": self.opts.max_iterations,
            }],
        )
        if self.opts.async_tools:
            try:
                session = self.client.beta.sessions.create(async_tools={"type": "enabled"}, **kwargs)
                res.async_tools = True
                return session.id
            except anthropic.BadRequestError as exc:
                if "async_tools_unsupported" not in str(exc.body if exc.body is not None else exc):
                    raise
                self.log(f"[{brief['country']}] async tools are not available for this agent; creating the session without them")
        session = self.client.beta.sessions.create(**kwargs)
        res.async_tools = False
        return session.id

    # -- events

    def _send(self, session_id: str, event: dict) -> None:
        for attempt in range(5):
            try:
                self.client.beta.sessions.events.send(session_id, events=[event])
                return
            except anthropic.BadRequestError as exc:
                self.log(f"  server refused {event['type']}: {exc.message}")
                return
            except (anthropic.APIConnectionError, anthropic.InternalServerError, anthropic.RateLimitError):
                time.sleep(2 ** attempt)
        self.log(f"  could not send {event['type']} after retries")

    def _answer(self, session_id: str, event: Any) -> None:
        if event.id in self.confirmed:
            return
        result, message = decide_confirmation(event)
        reply: dict[str, Any] = {"type": "user.tool_confirmation", "tool_use_id": event.id, "result": result}
        if message:
            reply["deny_message"] = message
        self.confirmed.add(event.id)
        self.pending_asks.pop(event.id, None)
        self.log(f"  {result} {getattr(event, 'name', '?')} (held for approval)")
        self._send(session_id, reply)

    def _record(self, event: Any, res: SessionResult, log_fh) -> None:
        try:
            log_fh.write(event.model_dump_json() + "\n")
        except Exception:  # an event the SDK cannot serialise must not stop the run
            log_fh.write(json.dumps({"type": getattr(event, "type", "?"), "id": getattr(event, "id", None)}) + "\n")
        t = getattr(event, "type", "")
        if t == "user.tool_confirmation":
            self.confirmed.add(getattr(event, "tool_use_id", ""))
        elif t in ("agent.tool_use", "agent.mcp_tool_use", "agent.custom_tool_use"):
            if getattr(event, "evaluated_permission", None) == "ask":
                self.pending_asks[event.id] = event
        elif t == "workflow_run.created":
            self.open_runs.add(event.workflow_run_id)
            self.log(f"  workflow run started: {getattr(event, 'name', '')}")
        elif t == "workflow_run.status_ended":
            self.open_runs.discard(event.workflow_run_id)
            self.log(f"  workflow run ended: {getattr(getattr(event, 'result', None), 'type', '?')}")
        elif t == "span.outcome_evaluation_end":
            entry = {"iteration": getattr(event, "iteration", None), "result": getattr(event, "result", None),
                     "explanation": getattr(event, "explanation", None)}
            res.outcome_results.append(entry)
            self.log(f"  grader, iteration {entry['iteration']}: {entry['result']}")
        elif t == "session.usage":
            cost = getattr(getattr(event, "usage", None), "list_cost", None)
            if cost is not None:
                res.list_cost = f"{cost.amount} {cost.currency}"
        elif t == "session.error":
            err = getattr(event, "error", None)
            msg = getattr(err, "message", None) or str(err)
            res.errors.append(msg)
            self.log(f"  session error: {msg}")
        elif t == "agent.message" and self.opts.verbose:
            for block in getattr(event, "content", []) or []:
                text = getattr(block, "text", "")
                if text:
                    self.log("  agent: " + text.strip().replace("\n", " ")[:300])

    def _terminal(self, event: Any, res: SessionResult) -> bool:
        t = getattr(event, "type", "")
        if t == "session.status_terminated":
            res.status = "terminated"
            return True
        if t != "session.status_idle":
            return False
        reason = getattr(getattr(event, "stop_reason", None), "type", None)
        res.stop_reason = reason
        if reason == "requires_action":
            return False
        if reason == "budget_reached":
            res.status = "budget_reached"
            return True
        if reason == "refusal":
            res.status = "refusal"
            return True
        if self.open_runs and not self.interrupted:
            return False  # the agent takes a turn on each run's end; wait for it
        if reason == "retries_exhausted":
            res.status = "failed"
            return True
        res.status = "deadline" if self.interrupted else "completed"
        return True

    def _follow(self, session_id: str, res: SessionResult, deadline: float, log_fh) -> None:
        reconnects = 0
        while True:
            try:
                with self.client.beta.sessions.events.stream(session_id) as stream:
                    # the stream buffers from here; read the history first (lossless reconnect)
                    last_status = None
                    for event in self.client.beta.sessions.events.list(session_id, order="asc"):
                        if getattr(event, "processed_at", None) is None or event.id in self.seen:
                            if getattr(event, "type", "").startswith("session.status_"):
                                last_status = event
                            continue
                        self.seen.add(event.id)
                        self._record(event, res, log_fh)
                        if getattr(event, "type", "").startswith("session.status_"):
                            last_status = event
                    for ev in list(self.pending_asks.values()):
                        self._answer(session_id, ev)
                    if last_status is not None and self._terminal(last_status, res):
                        return
                    for event in stream:
                        eid = getattr(event, "id", None)
                        if eid is None:
                            continue  # live previews carry no id
                        if eid not in self.seen:
                            self.seen.add(eid)
                            self._record(event, res, log_fh)
                            if eid in self.pending_asks:
                                self._answer(session_id, event)
                        if self._terminal(event, res):
                            return
                        self._check_deadline(session_id, res, deadline)
            except (anthropic.APIConnectionError, anthropic.APITimeoutError, anthropic.InternalServerError) as exc:
                self.log(f"  stream dropped ({type(exc).__name__}); reconnecting")
            reconnects += 1
            if reconnects > self.opts.max_reconnects:
                res.status = "error"
                res.errors.append("gave up following the stream after too many reconnects")
                return
            self._check_deadline(session_id, res, deadline)
            time.sleep(min(30, 2 ** min(reconnects, 5)))

    def _check_deadline(self, session_id: str, res: SessionResult, deadline: float) -> None:
        now = time.monotonic()
        if not self.wrap_up_sent and now > deadline:
            self.wrap_up_sent = True
            self.log(f"  [{res.country}] time limit reached; asking the agent to wrap up")
            res.errors.append("time limit reached; agent asked to wrap up")
            self._send(session_id, {"type": "user.message", "content": [{"type": "text", "text": (
                "The time for this run is up. Stop any workflow runs, do not start new searches, and write "
                "result.json and result.md now with what you have, marking unfinished series not_found with a "
                "note. Run the checker once and finish.")}]})
        elif not self.interrupted and now > deadline + self.opts.grace_minutes * 60:
            self.interrupted = True
            self.log(f"  [{res.country}] still running after the grace period; interrupting")
            res.errors.append("session interrupted after the grace period")
            self._send(session_id, {"type": "user.interrupt"})

    # -- outputs

    def _download(self, session_id: str, dest: Path, res: SessionResult) -> None:
        dest.mkdir(parents=True, exist_ok=True)
        for attempt in range(6):
            try:
                files = list(self.client.beta.files.list(scope_id=session_id, betas=[BETA]))
            except anthropic.APIError as exc:
                res.errors.append(f"listing outputs failed: {exc}")
                files = []
            if files:
                for f in files:
                    name = Path(f.filename).name or f.id
                    target = dest / name
                    self.client.beta.files.download(f.id, betas=[BETA]).write_to_file(target)
                    res.files.append(str(target))
                return
            time.sleep(5 * (attempt + 1))  # outputs can appear a little after the session idles
        res.errors.append("the session wrote no files to /mnt/session/outputs/")

    def _final_cost(self, session_id: str, res: SessionResult) -> None:
        try:
            s = self.client.beta.sessions.retrieve(session_id)
            cost = getattr(getattr(s, "usage", None), "list_cost", None)
            if cost is not None:
                res.list_cost = f"{cost.amount} {cost.currency}"
        except anthropic.APIError:
            pass

    # -- run

    def run(self, brief_path: Path) -> SessionResult:
        brief = json.loads(Path(brief_path).read_text(encoding="utf-8"))
        res = SessionResult(country=brief["country"], started_at=_now())
        dest = self.out_dir / slug(brief["country"])
        dest.mkdir(parents=True, exist_ok=True)
        try:
            brief_id = self.uploads.upload_bytes("brief.json", Path(brief_path).read_bytes(), "application/json")
            session_id = self._create(brief, brief_id, res)
            res.session_id = session_id
            res.trace_url = TRACE_URL.format(session_id=session_id)
            res.status = "running"
            (dest / "session.json").write_text(res.to_json(), encoding="utf-8")
            self.log(f"[{res.country}] session {session_id}: {res.trace_url}")
            deadline = time.monotonic() + self.opts.deadline_minutes * 60
            with open(dest / "events.jsonl", "a", encoding="utf-8") as log_fh:
                self._follow(session_id, res, deadline, log_fh)
            self._final_cost(session_id, res)
            self._download(session_id, dest, res)
        except anthropic.APIError as exc:
            res.status = "error"
            res.errors.append(f"{type(exc).__name__}: {exc}")
            self.log(f"[{res.country}] API error: {exc}")
        res.finished_at = _now()
        (dest / "session.json").write_text(res.to_json(), encoding="utf-8")
        self.log(f"[{res.country}] {res.status}; cost {res.list_cost or 'unknown'}; files: {', '.join(Path(f).name for f in res.files) or 'none'}")
        return res


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- many sessions


def run_briefs(brief_paths: list[Path], out_dir: Path, ids: AgentIds, opts: RunOptions, *,
               client: anthropic.Anthropic | None = None, parallel: int = 3,
               log: Callable[[str], None] = print) -> list[SessionResult]:
    client = client or anthropic.Anthropic()
    uploads = Uploads(client)
    lock = threading.Lock()

    def safe_log(msg: str) -> None:
        with lock:
            log(msg)

    def one(path: Path) -> SessionResult:
        return CountrySession(client, ids, opts, uploads, out_dir, safe_log).run(path)

    results: list[SessionResult] = []
    with ThreadPoolExecutor(max_workers=max(1, parallel)) as pool:
        futures = {pool.submit(one, p): p for p in brief_paths}
        for fut in as_completed(futures):
            try:
                results.append(fut.result())
            except Exception as exc:  # one country failing must not stop the others
                path = futures[fut]
                safe_log(f"[{path.stem}] failed: {exc!r}")
                results.append(SessionResult(country=path.stem, status="error", errors=[repr(exc)]))
    return sorted(results, key=lambda r: r.country)
