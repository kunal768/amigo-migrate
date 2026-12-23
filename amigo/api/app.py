"""The Amigo API (FastAPI). Everything lives under /api; the built UI is served
from the same origin, so there is no CORS configuration.

Auth: `Authorization: Bearer <token>` (API tokens) or the `amigo_session`
cookie (UI). Cookie-authenticated mutating requests must also send
`X-Amigo-Request: 1` (CSRF protection); Bearer requests don't need it.
"""

import json
import logging
import os
import queue
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from amigo import connections, contracts, ddl_review, drafts, review, settings
from amigo.api import configs as config_edit
from amigo.api import visibility
from amigo.auth import AuthError, AuthStore, LoginBlocked, Principal, SetupCodeError
from amigo.checker.config import Config, load_config
from amigo.cutover import CutoverError
from amigo.engine import writer_setup
from amigo.engine.connections import connect_reader
from amigo.envfile import EnvFileError, set_values
from amigo.models.endpoints import load_endpoints
from amigo.models.openai_compat import OpenAICompatibleClient
from amigo.models.probe import probe
from amigo.orchestrator import verification
from amigo.orchestrator.runner import Orchestrator, RunOptions, RunRefused
from amigo.orchestrator.states import STOPS, InvalidTransition
from amigo.orchestrator.store import Store
from amigo.project import is_example

log = logging.getLogger("amigo.api")
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
SESSION_COOKIE = "amigo_session"
CSRF_HEADER = "x-amigo-request"
MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
SSE_POLL_S = 0.25
SSE_HEARTBEAT_S = 15.0
NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
SOURCE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_$-]{0,62}$")  # a Postgres schema or MongoDB database


# ============================================================ run worker


class RunWorker:
    """Runs orchestrations one at a time, in the background."""

    def __init__(self):
        self._queue: queue.Queue = queue.Queue()
        self.active: set[str] = set()
        threading.Thread(target=self._loop, daemon=True, name="amigo-run-worker").start()

    def submit(self, run_id: str, fn: Callable[[], object]) -> None:
        self.active.add(run_id)
        self._queue.put((run_id, fn))

    def _loop(self) -> None:
        while True:
            run_id, fn = self._queue.get()
            try:
                fn()
            except Exception:  # the run's events and state record what happened; keep the worker alive
                log.exception("run %s stopped with an unexpected error", run_id)
            finally:
                self.active.discard(run_id)

    def idle(self) -> bool:
        return not self.active


# ============================================================ request models


class LoginBody(BaseModel):
    username: str
    password: str


class ConnectionBody(BaseModel):
    url: str | None = None
    host: str | None = None
    port: int | str | None = None
    database: str | None = None
    user: str | None = None
    password: str | None = None


class KeyBody(BaseModel):
    key: str


class DefaultEndpointBody(BaseModel):
    name: str


class SetupBody(BaseModel):
    code: str
    username: str
    password: str


class SourceBody(BaseModel):
    kind: str
    database: str | None = None


class StartRunBody(BaseModel):
    config: str = "demo"
    task: str = "demo"
    endpoint: str | None = None
    policy: str = "masked"
    max_attempts: int = Field(3, ge=1, le=10)
    dry_run: bool = False
    use_tools: bool | None = None
    sabotage: bool = False
    workers: int = Field(4, ge=1, le=16)


class StartVerifyBody(BaseModel):
    config: str = "demo"
    db: str = Field("target", pattern=r"^(target|staging)$")
    target_schema: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_$]{0,62}$")
    quarantine_table: str | None = Field(None, pattern=r"^[A-Za-z_][A-Za-z0-9_$]*\.[A-Za-z_][A-Za-z0-9_$]*$")
    run_id: str | None = Field(None, min_length=1, max_length=200)


class ConfirmBody(BaseModel):
    confirm: str


class RejectBody(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


class NewUserBody(BaseModel):
    username: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,64}$")
    password: str
    roles: list[str]


class UpdateUserBody(BaseModel):
    roles: list[str] | None = None
    disabled: bool | None = None
    password: str | None = None


class NewTokenBody(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    expires_in_days: float | None = Field(None, gt=0)


class SettingsBody(BaseModel):
    separation_of_duties: bool | None = None
    reveal_roles: list[str] | None = None  # roles allowed to reveal tagged values; [] for nobody
    profile_top_values: bool | None = None  # profiles list top values of low-cardinality columns


class ProfileBody(BaseModel):
    """What to profile. Default: the source of the project's checker config (or of `config`)."""

    config: str | None = None
    schemas: list[str] | None = None  # Postgres source schemas
    mongodb: str | None = None        # a MongoDB source database


class ReviewBody(BaseModel):
    """The Review screen's state: the contract as edited (items carry `why`), the task, the answers."""

    contract: dict
    task: str
    answers: dict[str, str] = {}


class ApproveContractBody(ReviewBody):
    confirm: str  # the draft's name, retyped


class DdlDraftBody(BaseModel):
    """Draft the target DDL of an approved contract (an empty target)."""

    note: str = ""                   # anything the DDL should follow, in plain words
    endpoint: str | None = None
    force: bool = False              # replace a DDL draft waiting for review


class DdlBody(BaseModel):
    files: dict[str, str]            # schema_file, indexes_file, constraints_file -> SQL


class ApproveDdlBody(DdlBody):
    confirm: str                     # the contract's name, retyped


class DraftBody(BaseModel):
    """A drafted contract: the goal in plain English, and where to draft from and for."""

    name: str
    goal: str
    endpoint: str | None = None       # default: the models file's default_endpoint
    schema_name: str | None = None    # Postgres source schema; default: the project config's
    mongodb: str | None = None        # a MongoDB source database instead
    target_schema: str = "app"        # the live target schema; its DDL comes from the project config
    force: bool = False


class RevealBody(BaseModel):
    """One sample row of a failed check. With engine_run_id and seq, the sample is in that chunk's
    failure; without them, in the run's final report. `column` limits the reveal to one tagged column."""
    check: str
    key: int
    engine_run_id: str | None = None
    seq: int | None = None
    column: str | None = None


class ColumnTagBody(BaseModel):
    config: str
    table: str
    column: str
    sensitive: bool


def bind_warning(host: str) -> str | None:
    """A warning when the server is reachable beyond this machine but session
    cookies would still be sent over plain HTTP."""
    if host in LOOPBACK_HOSTS or settings.cookie_secure():
        return None
    return (f"Amigo is listening on {host}, which other machines can reach, but AMIGO_COOKIE_SECURE is not set: "
            "session cookies will be sent without the Secure flag. Serve Amigo over HTTPS (for example behind a "
            "TLS-terminating proxy) and set AMIGO_COOKIE_SECURE=1, or bind to 127.0.0.1.")


# ============================================================ app factory


def create_app(
    state_db: str | Path | None = None,
    models_path: str | Path | None = None,
    client_factory=None,
    configs_dir: str | Path | None = None,
    tasks_dir: str | Path | None = None,
    ui_dist: str | Path | None = None,
    clock: Callable[[], float] = time.time,
) -> FastAPI:
    state_db = Path(state_db or settings.state_db_path())
    models_path = Path(models_path or settings.models_path())
    configs_dir = Path(configs_dir or settings.configs_dir())
    tasks_dir = Path(tasks_dir or settings.tasks_dir())
    ui_dist = Path(ui_dist or settings.ui_dist())

    store = Store(state_db)
    auth = AuthStore(state_db, clock=clock)
    orch = Orchestrator(store, **({"client_factory": client_factory} if client_factory else {}))
    worker = RunWorker()
    app = FastAPI(title="Amigo", docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)
    app.state.store, app.state.auth, app.state.orch, app.state.worker = store, auth, orch, worker

    @app.exception_handler(RuntimeError)
    def not_set_up(request: Request, exc: RuntimeError):
        if " is not set" not in str(exc):
            raise exc
        return JSONResponse({"detail": f"Amigo isn't fully set up: {str(exc).split(';')[0]}. An admin can "
                                       "finish it on the Setup page.", "setup": True}, 409)

    # ------------------------------------------------------------ auth dependencies

    def principal(request: Request) -> Principal:
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            who = auth.authenticate(header[7:].strip())
        elif token := request.cookies.get(SESSION_COOKIE):
            who = auth.authenticate(token)
            if who and request.method in MUTATING and request.headers.get(CSRF_HEADER) != "1":
                raise HTTPException(403, "cookie-authenticated requests must send X-Amigo-Request: 1")
        else:
            who = None
        if who is None:
            raise HTTPException(401, "not authenticated", headers={"WWW-Authenticate": "Bearer"})
        return who

    def require(permission: str):
        def dep(request: Request, who: Principal = Depends(principal)) -> tuple[Principal, str]:
            role = who.acting_role(permission)
            if role is None:
                if request.method in MUTATING:  # refused actions are audited too (reads are not audited)
                    run_id = request.path_params.get("run_id")
                    audit(who, ",".join(sorted(who.roles)), "denied", run_id, permission=permission,
                          method=request.method, path=request.url.path)
                raise HTTPException(403, f"requires the {permission!r} permission; you have {sorted(who.roles)}")
            return who, role
        return dep

    def require_any(*permissions: str):
        """Either permission will do (editing a draft: operators and approvers)."""
        def dep(request: Request, who: Principal = Depends(principal)) -> tuple[Principal, str]:
            role = next((r for p in permissions if (r := who.acting_role(p))), None)
            if role is None:
                if request.method in MUTATING:
                    audit(who, ",".join(sorted(who.roles)), "denied", None, permission=" or ".join(permissions),
                          method=request.method, path=request.url.path)
                raise HTTPException(403, f"requires the {' or '.join(map(repr, permissions))} permission; "
                                         f"you have {sorted(who.roles)}")
            return who, role
        return dep

    def audit(who: Principal | str, role: str, action: str, run_id: str | None = None, **detail) -> None:
        store.add_audit(who.username if isinstance(who, Principal) else who, role, action, run_id, detail)

    def get_run_or_404(run_id: str) -> dict:
        try:
            return store.get_run(run_id)
        except LookupError:
            raise HTTPException(404, f"no run {run_id}") from None

    def run_config(run: dict) -> Config:
        return Config.model_validate(run["snapshot"]["checker_config"])

    def client_address(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    # ------------------------------------------------------------ auth routes

    @app.post("/api/auth/login")
    def login(body: LoginBody, request: Request, response: Response):
        """Sign in with a username and password; sets the session cookie."""
        client = client_address(request)
        try:
            who, token = auth.login(body.username, body.password, client)
        except LoginBlocked as exc:
            audit(body.username, "-", "login_locked" if exc.newly_locked else "login_blocked",
                  reason=exc.reason, client=client)
            status = 423 if "locked" in exc.reason else 429
            return JSONResponse({"detail": exc.reason}, status, headers={"Retry-After": str(exc.retry_after)})
        except AuthError:
            audit(body.username, "-", "login_failed", client=client)
            raise HTTPException(401, "invalid username or password") from None
        audit(who, ",".join(sorted(who.roles)), "login", client=client)
        response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="strict", secure=settings.cookie_secure(),
                            max_age=12 * 3600, path="/api")
        return {"username": who.username, "roles": sorted(who.roles)}

    @app.get("/api/setup")
    def setup_status():
        """Whether the install still needs its first admin (no user exists yet)."""
        return {"needed": auth.needs_setup()}

    @app.post("/api/setup")
    def setup(body: SetupBody, request: Request, response: Response):
        """Create the first admin, with every role, using the one-time code amigo serve printed; signs them in."""
        client = client_address(request)
        if request.headers.get(CSRF_HEADER) != "1":  # no session yet, but a cross-site form must still fail
            raise HTTPException(403, "requests must send X-Amigo-Request: 1")
        if not auth.needs_setup():
            raise HTTPException(409, "setup is already done; sign in instead")
        try:
            who, token = auth.complete_setup(body.code, body.username, body.password, client)
        except LoginBlocked as exc:
            audit("(setup)", "-", "setup_blocked", reason=exc.reason, client=client)
            status = 423 if "locked" in exc.reason else 429
            return JSONResponse({"detail": exc.reason}, status, headers={"Retry-After": str(exc.retry_after)})
        except SetupCodeError as exc:
            audit("(setup)", "-", "setup_failed", client=client)
            raise HTTPException(409 if "already done" in str(exc) else 403, str(exc)) from None
        except AuthError as exc:  # the password rules, said the same way as on the Admin page
            raise HTTPException(400, str(exc)) from None
        audit(who, ",".join(sorted(who.roles)), "user_created", username=who.username, roles=sorted(who.roles),
              via="setup screen", client=client)
        response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="strict", secure=settings.cookie_secure(),
                            max_age=12 * 3600, path="/api")
        return {"username": who.username, "roles": sorted(who.roles)}

    @app.post("/api/auth/logout")
    def logout(response: Response, who: Principal = Depends(principal)):
        """End the current session."""
        if who.via == "session":
            auth.revoke_token(who.token_id)
        response.delete_cookie(SESSION_COOKIE, path="/api")
        audit(who, ",".join(sorted(who.roles)), "logout")
        return {"ok": True}

    @app.get("/api/me")
    def me(who: Principal = Depends(principal)):
        """The signed-in user and their roles."""
        current = auth.get_settings()
        return {"username": who.username, "roles": sorted(who.roles), "via": who.via,
                "can_reveal": who.reveal_role(current["reveal_roles"]) is not None,
                "settings": {"separation_of_duties": current["separation_of_duties"]}}

    # ------------------------------------------------------------ runs

    def run_view(run: dict) -> dict:
        view = {k: v for k, v in run.items() if k not in ("snapshot", "budgets")}
        snap = run.get("snapshot") or {}
        view["config_name"] = (snap.get("checker_config") or {}).get("name")
        view["config_file"] = Path(run["config_path"]).stem  # e.g. demo or demo_untagged
        view["model"] = (snap.get("endpoint") or {}).get("model")
        view["budgets"] = snap.get("budgets")
        view["interrupted"] = run["state"] not in STOPS and run["id"] not in worker.active
        tables = (snap.get("checker_config") or {}).get("tables", [])
        view["sensitive_columns"] = {t["name"]: [c["name"] for c in t["columns"] if c.get("sensitive")]
                                     for t in tables if any(c.get("sensitive") for c in t["columns"])}
        return view

    def missing_connections(config_file: Path, *, verify: bool = False) -> list[str]:
        """The connections a run (or a verification) needs that aren't set yet, by title."""
        kind = source_of(config_file)[0]
        names = ["source_mongodb" if kind == "mongodb" else "source", "target_read"]
        if not verify:
            names += ["staging", "staging_read"]
        missing = [connections.SLOTS[n].title for n in names
                   if not connections.describe(connections.SLOTS[n])["configured"]]
        if not verify and not writer_setup.describe()["configured"]:
            missing.append(writer_setup.SLOT.title)
        return missing

    def source_of(config_file: Path) -> tuple[str, str | None]:
        """A checker config's source kind and (MongoDB) database, from [source] even if its tables don't validate."""
        return config_edit.read_source(config_file)

    def refuse_unless_connected(config_file: Path, *, verify: bool = False) -> None:
        if missing := missing_connections(config_file, verify=verify):
            raise HTTPException(409, {"message": "Connect these databases first, on the Setup page: "
                                                 + ", ".join(missing) + ".", "setup": True, "missing": missing})
        # Grants change after setup (a restored dump can grant CREATE on public to everyone), so the
        # read-only logins are checked again at every start. A database that is down is left to the
        # run itself, which reports it.
        kind, database = source_of(config_file)
        reads = ["source_mongodb" if kind == "mongodb" else "source"] + (
            ["target_read"] if verify else ["staging_read", "target_read"])
        for name in reads:
            slot = connections.SLOTS[name]
            result = connections.test(slot, database=database if slot.kind == "mongodb" else None)
            record_test(name, result)
            if result.get("not_read_only"):
                raise HTTPException(409, {"message": f"{slot.title}: {result['message']}", "setup": True,
                                          "missing": [slot.title]})

    def record_test(name: str, result: dict) -> None:
        fp = writer_setup.fingerprint() if name == writer_setup.SLOT.name else connections.fingerprint(
            connections.SLOTS[name].env)
        if fp:
            auth.record_connection_test(name, fp, bool(result.get("ok")), str(result.get("message", ""))[:300])

    def failed_tests() -> dict[str, str]:
        """Saved connections whose last Test, of the string saved now, failed: slot -> message."""
        current = {n: connections.fingerprint(s.env) for n, s in connections.SLOTS.items()}
        current[writer_setup.SLOT.name] = writer_setup.fingerprint()
        return {n: t["message"] for n, t in auth.connection_tests().items()
                if not t["ok"] and t["fingerprint"] == current.get(n)}

    @app.post("/api/runs", status_code=202)
    def start_run(body: StartRunBody, ctx=Depends(require("operate"))):
        """Start a migration run (the agent writes the transforms)."""
        who, role = ctx
        if not NAME.match(body.config) or not NAME.match(body.task):
            raise HTTPException(400, "invalid config or task name")
        config_file, task_file = configs_dir / f"{body.config}.toml", tasks_dir / f"{body.task}.md"
        if body.config == "models" or not config_file.exists() or not task_file.exists():
            raise HTTPException(404, "unknown config or task")
        refuse_unless_connected(config_file)
        opts = RunOptions(config_path=str(config_file), task_path=str(task_file), models_path=str(models_path),
                          endpoint=body.endpoint, policy=body.policy, max_attempts=body.max_attempts,
                          use_tools=body.use_tools, started_by=who.username, dry_run=body.dry_run,
                          sabotage=body.sabotage, workers=body.workers)
        try:
            run_id = orch.start(opts)
        except (RunRefused, KeyError) as exc:
            audit(who, role, "run_refused", reason=str(exc), config=body.config, endpoint=body.endpoint)
            raise HTTPException(422, f"run refused: {exc}") from None
        run = store.get_run(run_id)
        audit(who, role, "run_started", run_id, config=body.config, endpoint=run["endpoint"], policy=body.policy,
              dry_run=body.dry_run, sabotage=body.sabotage, config_hash=run["config_hash"])
        worker.submit(run_id, lambda: orch.run(run_id))
        return {"id": run_id, "state": run["state"], "config_hash": run["config_hash"]}

    @app.get("/api/onboarding")
    def onboarding(_=Depends(require("read"))):
        """What a new install still needs before a first run: connections, a model, a valid checker
        config. Read from the settings only; the setup page's Test buttons do the network checks."""
        from amigo.checker.config import load_config

        steps = []
        config_name = settings.project().get("config", "migration")
        config_file = configs_dir / f"{config_name}.toml"
        (source_kind, source_database), config_error, tables = source_of(config_file), None, 0
        try:
            tables = len(load_config(config_file).tables)
        except (ValueError, OSError) as exc:
            config_error = str(exc)[:300]
        wanted = ["source_mongodb" if source_kind == "mongodb" else "source", "staging", "staging_read",
                  "target_read"]
        failed = failed_tests()
        conns = {n: connections.describe(connections.SLOTS[n])["configured"] and n not in failed for n in wanted}
        conns["target_write"] = writer_setup.describe()["configured"] and "target_write" not in failed
        steps.append({"id": "connections", "title": "Connect your databases", "done": all(conns.values()),
                      "detail": conns, "problems": {n: m for n, m in failed.items() if n in conns}})
        try:
            models = load_endpoints(models_path)
            default = models.endpoints.get(models.default_endpoint)
            # Usable: it exists and its key is set. Done: also answered a Test from the setup page with this
            # same model and URL (a stub endpoint, for tests and the demo, needs no test).
            model_ok = bool(default) and (not default.api_key_env or bool(os.environ.get(default.api_key_env)))
            tested = bool(default) and (default.stub or auth.tested_models().get(models.default_endpoint)
                                        == {"model": default.model, "base_url": default.base_url})
            model_detail = {"default_endpoint": models.default_endpoint,
                            "model": default.model if default else None,
                            "needs_key": bool(default and default.api_key_env and not model_ok),
                            "tested": tested}
        except (ValueError, OSError) as exc:
            model_ok, tested, model_detail = False, False, {"error": str(exc)[:300]}
        steps.append({"id": "model", "title": "Choose a model", "done": model_ok and tested, "detail": model_detail})
        draft = (configs_dir / f"{config_name}.draft.toml").is_file()
        example = is_example(config_file)  # amigo init's example config describes nothing yet
        steps.append({"id": "describe", "title": "Describe the migration",
                      "done": (config_error is None and tables > 0 and not example) or draft,
                      "detail": {"config": config_name, "tables": tables, "error": config_error, "draft": draft,
                                 "example": example,
                                 "source_kind": source_kind, "source_database": source_database}})
        task_name = settings.project().get("task", config_name)
        approval = (contracts.status(store, config_file, tasks_dir / f"{task_name}.md") if config_error is None
                    else {"approved": False, "problem": config_error})
        ddl_pending = config_error is None and contracts.ddl_pending(store, config_file)
        steps.append({"id": "contract", "title": "Review and approve the contract", "done": approval["approved"],
                      "detail": {"config": config_name, "task": task_name, "draft": draft, **approval,
                                 "ddl_pending": ddl_pending,
                                 "ddl_draft": ddl_pending and drafts.ddl_draft_paths(configs_dir.parent, config_name)["schema_file"].is_file()}})
        # Runs need the databases, a usable model and an approved contract. An untested model shows as open on
        # the checklist but doesn't block a run.
        ready = steps[0]["done"] and model_ok and steps[3]["done"]
        steps.append({"id": "first_run", "title": "Start a dry run", "done": bool(store.list_runs(limit=1)),
                      "detail": {}})
        return {"ready": ready, "steps": steps}

    def approved_task(config_path: Path) -> Path | None:
        """The task a config was approved with (None: no approval yet)."""
        latest = store.latest_approval(str(config_path.resolve()))
        return Path(latest["task_path"]) if latest else None

    @app.get("/api/catalog")
    def catalog(_=Depends(require("read"))):
        """What a new run can use: configs (tables, tagged columns, invariants,
        estimated chunks), endpoints (name, locality, model; never keys), tasks."""
        from amigo.checker.config import load_config

        models = load_endpoints(models_path)
        configs = []
        for path in sorted(configs_dir.glob("*.toml")):
            if path.stem == "models" or not NAME.match(path.stem):
                continue
            try:
                cfg = load_config(path)
            except (ValueError, OSError) as exc:  # pydantic and TOML errors are ValueErrors; shown, not hidden
                configs.append({"name": path.stem, "error": str(exc)[:300]})
                continue
            rows = _estimated_rows([t.source_table for t in cfg.tables])
            configs.append({
                "name": path.stem, "title": cfg.name,
                "sensitive": any(c.sensitive for t in cfg.tables for c in t.columns),
                "tables": [{
                    "name": t.name, "source_table": t.source_table, "key": t.key, "chunk_rows": t.chunk_rows,
                    "sample": t.sample, "estimated_rows": rows.get(t.source_table),
                    "estimated_chunks": -(-rows[t.source_table] // t.chunk_rows) if rows.get(t.source_table) else None,
                    "columns": [{"name": c.name, "sensitive": c.sensitive, "key": c.name == t.key} for c in t.columns],
                    "quarantine": t.quarantine.reason if t.quarantine else None,
                } for t in cfg.tables],
                "invariants": [i.name for i in cfg.invariants],
                "approval": contracts.status(store, path, approved_task(path)),
            })
        return {
            "configs": configs,
            "endpoints": [{"name": n, "locality": e.locality, "model": e.model, "supports_tools": e.supports_tools,
                           "stub": e.stub} for n, e in models.endpoints.items()],
            "default_endpoint": models.default_endpoint,
            "tasks": sorted(p.stem for p in tasks_dir.glob("*.md") if NAME.match(p.stem)),
            "policies": ["masked", "schema_only", "raw"],
        }

    def with_stats(views: list[dict]) -> list[dict]:
        """Rows moved, chunks and checks for each run: two batched ledger queries."""
        by_db: dict[str, dict[str, dict]] = {"target": {}, "staging": {}}
        for v in views:
            if v["load_run_id"]:
                by_db["target"][v["load_run_id"]] = v
            elif v["sample_run_ids"]:
                by_db["staging"][v["sample_run_ids"][-1]] = v
        for v in views:
            v.update(rows_moved=None, chunks_done=None, chunks_total=None, checks_passed=None, checks_total=None)
        for db, engine_runs in by_db.items():
            for engine_run_id, stats in _engine_stats(db, list(engine_runs)).items():
                engine_runs[engine_run_id].update(stats)
        return views

    @app.get("/api/runs")
    def list_runs(_=Depends(require("read"))):
        """Every run, newest first, with rows moved, chunks and checks."""
        return with_stats([run_view(r) for r in store.list_runs()])

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str, _=Depends(require("read"))):
        """One run."""
        return with_stats([run_view(get_run_or_404(run_id))])[0]

    @app.post("/api/runs/{run_id}/resume", status_code=202)
    def resume_run(run_id: str, ctx=Depends(require("operate"))):
        """Resume a run that stopped before it finished."""
        who, role = ctx
        run = get_run_or_404(run_id)
        if run["state"] in STOPS or run_id in worker.active:
            raise HTTPException(409, f"run is {run['state']}{' and running' if run_id in worker.active else ''}")
        audit(who, role, "run_resumed", run_id, from_state=run["state"], config_hash=run["config_hash"])
        worker.submit(run_id, lambda: orch.run(run_id))
        return {"id": run_id, "state": run["state"]}

    @app.get("/api/runs/{run_id}/events")
    def run_events(run_id: str, request: Request, after: int = 0, _=Depends(require("read"))):
        """The run's events as a server-sent event stream, from `after` or Last-Event-ID."""
        get_run_or_404(run_id)
        last = int(request.headers.get("last-event-id") or after or 0)

        def stream():
            nonlocal last
            quiet_since = time.monotonic()
            while True:
                batch = store.events_after(run_id, last)
                for e in batch:
                    last = e["id"]
                    data = {k: e[k] for k in ("id", "ts", "state", "attempt", "type", "payload")}
                    yield f"id: {e['id']}\nevent: {e['type']}\ndata: {json.dumps(data, default=str)}\n\n"
                if batch:
                    quiet_since = time.monotonic()
                    continue
                if store.get_run(run_id)["state"] in STOPS and run_id not in worker.active:
                    yield "event: end\ndata: {}\n\n"
                    return
                if time.monotonic() - quiet_since > SSE_HEARTBEAT_S:
                    yield ": keep-alive\n\n"
                    quiet_since = time.monotonic()
                time.sleep(SSE_POLL_S)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/runs/{run_id}/chunks")
    def run_chunks(run_id: str, _=Depends(require("read"))):
        """Each engine run's chunks with their status and failures."""
        run = get_run_or_404(run_id)
        cfg = run_config(run)
        engine_runs = [("staging", "sample", r) for r in run["sample_run_ids"]]
        if run["load_run_id"]:
            engine_runs.append(("target", "full", run["load_run_id"]))
        out = []
        for db, mode, engine_run_id in engine_runs:
            rows = _ledger_chunks(db, engine_run_id)
            out.append({"engine_run_id": engine_run_id, "db": db, "mode": mode,
                        "chunks": [visibility.chunk(cfg, r) for r in rows]})
        return out

    @app.get("/api/runs/{run_id}/report")
    def run_report(run_id: str, _=Depends(require("read"))):
        """The final check's report."""
        run = get_run_or_404(run_id)
        rep = _ledger_report(run["load_run_id"]) if run["load_run_id"] else None
        return {"run_id": run_id, "load_run_id": run["load_run_id"], "report": visibility.report(run_config(run), rep)}

    # ------------------------------------------------------------ revealing tagged values

    def reveal_principal(request: Request, who: Principal) -> str:
        """The role that lets `who` reveal, or a 403 (audited) when no admin has granted it to any of theirs."""
        role = who.reveal_role(auth.get_settings()["reveal_roles"])
        if role is None:
            audit(who, ",".join(sorted(who.roles)), "denied", request.path_params.get("run_id"),
                  permission="reveal", method=request.method, path=request.url.path)
            raise HTTPException(403, "revealing tagged values needs a role an admin has allowed to reveal")
        return role

    def revealed(who: Principal, role: str, run_id: str | None, cfg: Config, table: str, sample: dict | None,
                 body, **where) -> dict:
        if sample is None:
            raise HTTPException(404, f"no sample row with key {body.key} in {body.check}")
        try:
            out = visibility.reveal_sample(cfg, table, sample, body.column)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        if not out["columns"]:
            raise HTTPException(400, f"{table} has no tagged columns")
        # The audit names what was revealed, never the values.
        audit(who, role, "revealed", run_id, table=table, columns=out["columns"], key=body.key, check=body.check, **where)
        return out

    @app.post("/api/runs/{run_id}/reveal")
    def reveal_run_sample(run_id: str, body: RevealBody, request: Request, who: Principal = Depends(principal)):
        """Raw values of tagged columns in one sample row of a failed check (a role an admin allowed; audited)."""
        role = reveal_principal(request, who)
        run = get_run_or_404(run_id)
        cfg = run_config(run)
        if body.engine_run_id is not None:
            if body.seq is None:
                raise HTTPException(400, "seq is required with engine_run_id")
            if body.engine_run_id in run["sample_run_ids"]:
                db = "staging"
            elif body.engine_run_id == run["load_run_id"]:
                db = "target"
            else:
                raise HTTPException(404, f"{body.engine_run_id} is not one of this run's loads")
            with connect_reader(db) as conn:
                row = conn.execute("SELECT table_name, failure FROM amigo_meta.chunks WHERE run_id = %s AND seq = %s "
                                   "AND failure ? %s", (body.engine_run_id, body.seq, body.check)).fetchone()
            if row is None:
                raise HTTPException(404, f"no failure {body.check} in chunk {body.seq}")
            table, failure = row
            return revealed(who, role, run_id, cfg, table, visibility.find_sample([failure[body.check]], body.key),
                            body, engine_run_id=body.engine_run_id, seq=body.seq)
        rep = _ledger_report(run["load_run_id"]) if run["load_run_id"] else None
        check = next((c for c in (rep or {}).get("checks", []) if c.get("name") == body.check), None)
        if check is None:
            raise HTTPException(404, f"no check {body.check} in this run's final report")
        return revealed(who, role, run_id, cfg, check.get("table"), visibility.find_sample(check.get("failures", []), body.key),
                        body, report="final")

    @app.post("/api/verifications/{ver_id}/reveal")
    def reveal_verification_sample(ver_id: str, body: RevealBody, request: Request,
                                   who: Principal = Depends(principal)):
        """Raw values of tagged columns in one sample row of a verification (a role an admin allowed; audited)."""
        role = reveal_principal(request, who)
        v = get_verification_or_404(ver_id)
        cfg = Config.model_validate(v["snapshot"])
        check = next((c for c in (v["report"] or {}).get("checks", []) if c.get("name") == body.check), None)
        if check is None:
            raise HTTPException(404, f"no check {body.check} in this verification's report")
        return revealed(who, role, None, cfg, check.get("table"), visibility.find_sample(check.get("failures", []), body.key),
                        body, verification=ver_id)

    # ------------------------------------------------------------ verify mode

    def verification_view(v: dict, detail: bool = False) -> dict:
        view = {k: v[k] for k in ("id", "created_at", "updated_at", "state", "db", "target_schema",
                                  "quarantine_table", "quarantine_run_id", "started_by", "config_hash", "error")}
        view["config"] = Path(v["config_path"]).stem
        view["interrupted"] = v["state"] not in verification.FINAL and v["id"] not in worker.active
        report = v["report"]
        view["checks_passed"], view["checks_total"] = (report["checks_passed"], report["checks_total"]) if report \
            else (None, None)
        if detail:
            cfg = Config.model_validate(v["snapshot"])
            view["report"] = visibility.report(cfg, report)
            view["tables"] = verification.chunks(store, v["id"])
            view["sensitive_columns"] = {t.name: sorted(t.sensitive_columns()) for t in cfg.tables
                                         if t.sensitive_columns()}
        return view

    def get_verification_or_404(ver_id: str) -> dict:
        try:
            return store.get_verification(ver_id)
        except LookupError:
            raise HTTPException(404, f"no verification {ver_id}") from None

    profiles_dir = configs_dir.parent / "profiles"

    def every_tag() -> set[tuple[str, str]]:
        """The tagged source columns of every contract in configs/, drafts included (a drafted tag counts
        from the moment the draft exists). A config that doesn't load adds none."""
        from amigo import profile

        hide: set[tuple[str, str]] = set()
        for path in sorted(configs_dir.glob("*.toml")):
            if path.stem == "models":
                continue
            try:
                hide |= profile.hidden_columns(load_config(path))
            except (ValueError, OSError):
                continue
        return hide

    @app.post("/api/profile")
    def create_profile(body: ProfileBody, ctx=Depends(require("operate"))):
        """Profile the source through its read-only login, save it with the project, and return it. No raw
        values unless an admin turned on profile_top_values, and never for tagged columns."""
        from amigo import profile

        who, role = ctx
        name = body.config or settings.project().get("config", "migration")
        if not NAME.match(name) or name == "models" or not (configs_dir / f"{name}.toml").exists():
            raise HTTPException(404, "unknown config")
        try:
            cfg = load_config(configs_dir / f"{name}.toml")
        except (ValueError, OSError) as exc:
            raise HTTPException(400, f"the checker config doesn't load: {str(exc).splitlines()[0]}") from None
        if body.mongodb and body.schemas:
            raise HTTPException(400, "give schemas or mongodb, not both")
        bad = [s for s in (body.schemas or []) + ([body.mongodb] if body.mongodb else []) if not SOURCE_NAME.match(s)]
        if bad:
            raise HTTPException(400, f"invalid schema or database name {bad[0]!r}")
        if body.mongodb:
            source = profile.ProfileSource("mongodb", database=body.mongodb)
        elif body.schemas:
            source = profile.ProfileSource("postgres", schemas=body.schemas)
        else:
            source = profile.source_from_config(cfg)
        top = auth.get_settings()["profile_top_values"]
        try:
            result = profile.build_profile(source, top_values=top, hide=profile.hidden_columns(cfg))
        except (profile.ProfileError, RuntimeError, psycopg.Error) as exc:
            audit(who, role, "profile_failed", profile=source.name, error=str(exc).splitlines()[0][:300])
            raise HTTPException(400, f"profiling failed: {str(exc).splitlines()[0]}") from None
        profile.save(result, profiles_dir)
        audit(who, role, "profiled", profile=result["name"], raw_values=result["raw_values"],
              tables=len(result["tables"]))
        return profile.without_tagged(result, profile.hidden_columns(cfg) | every_tag())

    @app.get("/api/profile")
    def get_profile(name: str | None = None, _=Depends(require("read"))):
        """A saved profile by name, else the most recent; and the names of all saved profiles."""
        from amigo import profile

        try:
            found = profile.load(name, profiles_dir)
        except profile.ProfileError as exc:
            raise HTTPException(400, str(exc)) from None
        if found is None:
            raise HTTPException(404, "no profile yet: POST /api/profile or amigo profile")
        # Cut tagged columns with every contract's tags as they are now, drafts included: a column tagged
        # after the profile was saved shows its name and type only, like one tagged before.
        return {"profile": profile.without_tagged(found, every_tag()), "saved": profile.saved(profiles_dir)}

    @app.post("/api/drafts")
    def create_draft(body: DraftBody, ctx=Depends(require("operate"))):
        """A model drafts the contract: configs/<name>.draft.toml and tasks/<name>.draft.md. The target
        DDL is the project config's (its live schema must be target_schema). A draft is for review: no run
        uses it until a person approves it."""
        from amigo import profile
        from amigo.drafter import DraftError, draft

        who, role = ctx
        if not drafts.NAME.match(body.name):
            raise HTTPException(400, "invalid draft name: lower-case letters, digits and _")
        if not body.goal.strip() or len(body.goal) > 4000:
            raise HTTPException(400, "give a goal of at most 4,000 characters")
        names = [n for n in (body.schema_name, body.mongodb, body.target_schema) if n]
        if any(not SOURCE_NAME.match(n) for n in names) or (body.schema_name and body.mongodb):
            raise HTTPException(400, "invalid schema or database name (give schema_name or mongodb, not both)")
        config_file = configs_dir / f"{settings.project().get('config', 'migration')}.toml"
        project_cfg = load_config(config_file) if config_file.is_file() else None
        if (project_cfg is None or project_cfg.live_schema != body.target_schema) and not drafts.target_is_empty(body.target_schema):
            raise HTTPException(400, f"no target DDL for {body.target_schema}: the project config's live schema "
                                     "must be the target (or use amigo draft --target-ddl)")
        if body.mongodb:
            source = profile.ProfileSource("mongodb", database=body.mongodb)
        elif body.schema_name:
            source = profile.ProfileSource("postgres", schemas=[body.schema_name])
        elif project_cfg is not None:
            source = profile.source_from_config(project_cfg)
        else:
            raise HTTPException(400, "no source: give schema_name or mongodb (the project has no config to read it from)")
        models = load_endpoints(models_path)
        endpoint = models.endpoints.get(body.endpoint or models.default_endpoint)
        if endpoint is None:
            raise HTTPException(404, "unknown endpoint")
        ddl = (drafts.relative_ddl({k: getattr(project_cfg.target_ddl, k) for k in drafts.DDL_FILES}, configs_dir)
               if project_cfg is not None and project_cfg.live_schema == body.target_schema else {})
        try:
            planned = drafts.relative_ddl(drafts.planned_ddl(configs_dir.parent, body.name), configs_dir)
            tagged = profile.hidden_columns(project_cfg) if project_cfg is not None else set()
            inputs = drafts.gather(body.goal, source, body.target_schema, ddl, tagged,
                                   auth.get_settings()["profile_top_values"], planned=planned)
            result = draft(inputs, (client_factory or OpenAICompatibleClient)(endpoint), endpoint,
                           max_cost_usd=models.budgets.max_cost_usd)
            config_path, task_path = drafts.write(result, body.name, configs_dir, tasks_dir,
                                                  drafts.header(body.goal, endpoint, result), force=body.force)
        except DraftError as exc:
            audit(who, role, "draft_failed", name=body.name, endpoint=endpoint.name, errors=exc.errors[:20], **exc.usage)
            raise HTTPException(422, {"message": str(exc), "errors": exc.errors[:20], "usage": exc.usage}) from None
        except (drafts.DraftRefused, profile.ProfileError) as exc:
            raise HTTPException(400, str(exc)) from None
        store.set_draft_request(body.name, who.username, body.goal, endpoint.name, result.usage,
                                review.drafted_contract(config_path))
        audit(who, role, "drafted", name=body.name, endpoint=endpoint.name, attempts=result.attempts,
              tables=len(result.config.tables), open_questions=len(result.open_questions),
              forced_tags=result.forced_tags, **result.usage)
        return {"name": body.name, "config": config_path.name, "task": task_path.name, "attempts": result.attempts,
                "tables": [t.name for t in result.config.tables], "invariants": len(result.config.invariants),
                "open_questions": result.open_questions, "forced_tags": result.forced_tags, "usage": result.usage}

    review_paths = review.Paths(configs_dir, tasks_dir)

    @app.get("/api/drafts")
    def list_drafts(_=Depends(require("read"))):
        """Drafts waiting for review."""
        return review.list_drafts(review_paths, store)

    def load_review(name: str) -> dict:
        try:
            return review.load(review_paths, store, name)
        except review.ReviewError as exc:
            raise HTTPException(400, str(exc)) from None
        except FileNotFoundError:
            raise HTTPException(404, f"no draft {name}") from None

    @app.get("/api/drafts/{name}")
    def get_draft(name: str, _=Depends(require("read"))):
        """A draft for the Review screen: the draft, the approved contract it would replace (or null), the
        open questions, and the tags only an approver may remove. A contract holds no data values."""
        return load_review(name)

    @app.put("/api/drafts/{name}")
    def save_draft(name: str, body: ReviewBody, ctx=Depends(require_any("operate", "decide"))):
        """Save edits into the draft. Removing a sensitive tag (or the column that has it) needs an approver."""
        who, role = ctx
        load_review(name)
        try:
            saved = review.save(review_paths, store, name, body.contract, body.task, body.answers,
                                may_remove_tags=who.acting_role("decide") is not None)
        except PermissionError as exc:
            audit(who, role, "denied", None, reason="sensitive_tag_removal", contract=name, detail=str(exc))
            raise HTTPException(403, str(exc)) from None
        except review.ReviewError as exc:
            raise HTTPException(422, {"message": str(exc), "errors": exc.errors}) from None
        for tag in saved["removed_tags"]:
            audit(who, who.acting_role("decide"), "sensitive_tag_removed", contract=name, column=tag, stage="draft")
        audit(who, role, "draft_edited", contract=name)
        return load_review(name)

    @app.post("/api/drafts/{name}/approve")
    def approve_draft(name: str, body: ApproveContractBody, ctx=Depends(require("decide"))):
        """Approve the draft as edited: writes configs/<name>.toml and tasks/<name>.md, records their SHA-256
        with who and when. The approver can't be the person who asked for the draft (separation of duties)."""
        who, role = ctx
        current = load_review(name)
        if body.confirm != name:
            raise HTTPException(400, "confirm must be the draft's name, retyped")
        request = current["request"] or {}
        if auth.get_settings()["separation_of_duties"] and request.get("requested_by") == who.username:
            audit(who, role, "denied", None, reason="separation_of_duties", attempted="approve_contract", contract=name)
            raise HTTPException(403, "separation of duties: the person who asked for a draft can't approve it")
        try:
            done = review.approve(review_paths, store, name, body.contract, body.task, body.answers, who.username)
        except review.ReviewError as exc:
            audit(who, role, "approve_contract_refused", contract=name, reason=str(exc), errors=exc.errors[:20])
            raise HTTPException(422, {"message": str(exc), "errors": exc.errors}) from None
        approval = done["approval"]
        for tag in done["removed_tags"]:
            audit(who, role, "sensitive_tag_removed", contract=name, column=tag, stage="approval")
        audit(who, role, "contract_approved", contract=name, requested_by=request.get("requested_by"),
              config_sha256=approval["config_sha256"], task_sha256=approval["task_sha256"],
              ddl_sha256=approval["ddl_sha256"], answers=approval["answers"], **done["changes"])
        return {"name": name, "approved_by": who.username, "approved_at": approval["ts"],
                "config_sha256": approval["config_sha256"], "task_sha256": approval["task_sha256"]}

    @app.delete("/api/drafts/{name}")
    def discard_draft(name: str, ctx=Depends(require_any("operate", "decide"))):
        """Discard a draft: deletes its files and the draft request."""
        who, role = ctx
        load_review(name)
        review.discard(review_paths, store, name)
        audit(who, role, "draft_discarded", contract=name)
        return {"name": name}

    def load_ddl_review(name: str) -> dict:
        try:
            return ddl_review.load(configs_dir, store, name)
        except review.ReviewError as exc:
            raise HTTPException(400, str(exc)) from None
        except ddl_review.NoContract as exc:
            raise HTTPException(409, str(exc)) from None
        except FileNotFoundError:
            raise HTTPException(404, f"no DDL draft for {name}") from None

    def ddl_files(body: DdlBody) -> dict[str, str]:
        if set(body.files) != set(drafts.DDL_FILES):
            raise HTTPException(422, "files must hold schema_file, indexes_file and constraints_file")
        return body.files

    @app.get("/api/ddl")
    def list_ddl(_=Depends(require("read"))):
        """Approved contracts whose target DDL is still to be drafted or approved (an empty target)."""
        return ddl_review.list_pending(configs_dir, store)

    @app.post("/api/drafts/{name}/ddl")
    def draft_target_ddl(name: str, body: DdlDraftBody, ctx=Depends(require("operate"))):
        """A model drafts the target DDL of an approved contract, for an empty target: ddl/<name>.draft/. It is
        built in a rolled-back scratch schema on staging and compared with the contract before it is saved."""
        from amigo import profile
        from amigo.drafter import DraftError
        from amigo.drafter.ddl import draft_ddl

        who, role = ctx
        if len(body.note) > 4000:
            raise HTTPException(400, "give a note of at most 4,000 characters")
        try:
            config_path, cfg, approval = ddl_review.approved_contract(configs_dir, store, name)
        except review.ReviewError as exc:
            raise HTTPException(400, str(exc)) from None
        except ddl_review.NoContract as exc:
            raise HTTPException(409, str(exc)) from None
        if not contracts.ddl_pending(store, config_path):
            raise HTTPException(409, f"the target DDL of {name} is already approved; a contract with a target that "
                                     "has tables doesn't need one drafted")
        models = load_endpoints(models_path)
        endpoint = models.endpoints.get(body.endpoint or models.default_endpoint)
        if endpoint is None:
            raise HTTPException(404, "unknown endpoint")
        try:
            inputs = drafts.ddl_inputs(cfg, Path(approval["task_path"]).read_text(), approval["answers"] or {},
                                       body.note, profile.source_from_config(cfg), profile.hidden_columns(cfg),
                                       auth.get_settings()["profile_top_values"])
            result = draft_ddl(inputs, (client_factory or OpenAICompatibleClient)(endpoint), endpoint,
                               check=drafts.ddl_check(inputs.tables), max_cost_usd=models.budgets.max_cost_usd)
            drafts.write_ddl_draft(result.files, configs_dir.parent, name, force=body.force)
        except DraftError as exc:
            audit(who, role, "ddl_draft_failed", contract=name, endpoint=endpoint.name, errors=exc.errors[:20],
                  **exc.usage)
            raise HTTPException(422, {"message": str(exc), "errors": exc.errors[:20], "usage": exc.usage}) from None
        except (drafts.DraftRefused, profile.ProfileError) as exc:
            raise HTTPException(400, str(exc)) from None
        store.set_ddl_request(name, who.username, endpoint.name, result.usage,
                              {"reasons": result.reasons, "open_questions": result.open_questions}, result.files)
        audit(who, role, "ddl_drafted", contract=name, endpoint=endpoint.name, attempts=result.attempts,
              open_questions=len(result.open_questions), **result.usage)
        return {"name": name, "attempts": result.attempts, "open_questions": result.open_questions,
                "usage": result.usage}

    @app.get("/api/drafts/{name}/ddl")
    def get_ddl_draft(name: str, _=Depends(require("read"))):
        """A DDL draft for the Review screen: the three files, the tables and columns the contract needs,
        the model's reason per table, and the DDL already approved (or null)."""
        return load_ddl_review(name)

    @app.put("/api/drafts/{name}/ddl")
    def save_ddl_draft(name: str, body: DdlBody, ctx=Depends(require_any("operate", "decide"))):
        """Save edits into the DDL draft. They must pass the static check and build in a scratch schema."""
        who, role = ctx
        load_ddl_review(name)
        try:
            ddl_review.save(configs_dir, store, name, ddl_files(body))
        except review.ReviewError as exc:
            raise HTTPException(422, {"message": str(exc), "errors": exc.errors}) from None
        audit(who, role, "ddl_edited", contract=name)
        return load_ddl_review(name)

    @app.post("/api/drafts/{name}/ddl/approve")
    def approve_ddl_draft(name: str, body: ApproveDdlBody, ctx=Depends(require("decide"))):
        """Approve the DDL as edited: writes the files the contract's target_ddl names and records their
        SHA-256. The approver can't be the person who asked for the DDL draft (separation of duties)."""
        who, role = ctx
        current = load_ddl_review(name)
        if body.confirm != name:
            raise HTTPException(400, "confirm must be the contract's name, retyped")
        request = current["request"] or {}
        if auth.get_settings()["separation_of_duties"] and request.get("requested_by") == who.username:
            audit(who, role, "denied", None, reason="separation_of_duties", attempted="approve_ddl", contract=name)
            raise HTTPException(403, "separation of duties: the person who asked for a DDL draft can't approve it")
        try:
            done = ddl_review.approve(configs_dir, store, name, ddl_files(body), who.username)
        except review.ReviewError as exc:
            audit(who, role, "approve_ddl_refused", contract=name, reason=str(exc), errors=exc.errors[:20])
            raise HTTPException(422, {"message": str(exc), "errors": exc.errors}) from None
        approval = done["approval"]
        audit(who, role, "ddl_approved", contract=name, requested_by=request.get("requested_by"),
              ddl_sha256=approval["ddl_sha256"], contract_approval_id=approval["approval_id"],
              edited_files=done["edited_files"])
        return {"name": name, "approved_by": who.username, "approved_at": approval["ts"],
                "ddl_sha256": approval["ddl_sha256"]}

    @app.delete("/api/drafts/{name}/ddl")
    def discard_ddl_draft(name: str, ctx=Depends(require_any("operate", "decide"))):
        """Discard a DDL draft: deletes ddl/<name>.draft/ and the request."""
        who, role = ctx
        load_ddl_review(name)
        ddl_review.discard(configs_dir, store, name)
        audit(who, role, "ddl_draft_discarded", contract=name)
        return {"name": name}

    @app.post("/api/verifications", status_code=202)
    def start_verification(body: StartVerifyBody, ctx=Depends(require("operate"))):
        """The checker alone, against a target another tool loaded, on the server's read connections."""
        who, role = ctx
        if not NAME.match(body.config) or body.config == "models" or not (configs_dir / f"{body.config}.toml").exists():
            raise HTTPException(404, "unknown config")
        refuse_unless_connected(configs_dir / f"{body.config}.toml", verify=True)
        try:
            quarantine_run_id = verification.load_run_id(store, body.run_id)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        ver_id = verification.create(store, str(configs_dir / f"{body.config}.toml"), body.db, body.target_schema,
                                     body.quarantine_table, quarantine_run_id, who.username)
        v = store.get_verification(ver_id)
        audit(who, role, "verify_started", ver_id, config=body.config, db=body.db, target_schema=body.target_schema,
              quarantine_table=body.quarantine_table, quarantine_run_id=quarantine_run_id, given_run_id=body.run_id,
              config_hash=v["config_hash"])
        worker.submit(ver_id, lambda: verification.run(store, ver_id))
        return {"id": ver_id, "state": v["state"]}

    @app.get("/api/verifications")
    def list_verifications(_=Depends(require("read"))):
        """Every verification, newest first."""
        return [verification_view(v) for v in store.list_verifications()]

    @app.get("/api/verifications/{ver_id}")
    def get_verification(ver_id: str, _=Depends(require("read"))):
        """One verification: state, each table's chunks, and the report."""
        return verification_view(get_verification_or_404(ver_id), detail=True)

    # ------------------------------------------------------------ evaluations (started with `amigo eval`)

    def evaluation_view(e: dict, detail: bool = False) -> dict:
        result = e["result"] or {}
        out = {k: e[k] for k in ("id", "state", "suite", "endpoint", "model", "mode", "started_by",
                                 "created_at", "updated_at")}
        out |= {"summary": result.get("summary"), "complete": result.get("complete", False),
                "repeat": result.get("repeat"), "tasks": len(result.get("tasks", []))}
        if detail:  # check names, counts, tokens and costs only: an evaluation result holds no data values
            out |= {"tasks": result.get("tasks", []), "result": result}
        return out

    @app.get("/api/evaluations")
    def list_evaluations(_=Depends(require("read"))):
        """Every model evaluation (amigo eval), newest first, with its summary."""
        return [evaluation_view(e) for e in store.list_evaluations()]

    @app.get("/api/evaluations/{eval_id}")
    def get_evaluation(eval_id: str, _=Depends(require("read"))):
        """One evaluation: each task's runs and summary, and the full amigo-eval/1 result."""
        try:
            return evaluation_view(store.get_evaluation(eval_id), detail=True)
        except LookupError:
            raise HTTPException(404, f"no evaluation {eval_id}") from None

    # ------------------------------------------------------------ decisions

    def check_duties(who: Principal, role: str, action: str, run: dict) -> None:
        if auth.get_settings()["separation_of_duties"] and run["started_by"] == who.username:
            audit(who, role, "denied", run["id"], reason="separation_of_duties", attempted=action)
            raise HTTPException(403, "separation of duties: the user who started a run can't decide on it")

    @app.post("/api/runs/{run_id}/approve")
    def approve(run_id: str, body: ConfirmBody, ctx=Depends(require("decide"))):
        """Approve: cut over (send the run id as `confirm`)."""
        who, role = ctx
        run = get_run_or_404(run_id)
        if body.confirm != run_id:
            raise HTTPException(400, "confirm must be the run id, retyped")
        check_duties(who, role, "approve", run)
        try:
            run = orch.approve(run_id, who.username)
        except (InvalidTransition, CutoverError) as exc:
            audit(who, role, "approve_refused", run_id, reason=str(exc), config_hash=run["config_hash"])
            raise HTTPException(409, str(exc)) from None
        audit(who, role, "approved", run_id, load_run_id=run["load_run_id"], config_hash=run["config_hash"])
        return run_view(run)

    @app.post("/api/runs/{run_id}/reject")
    def reject(run_id: str, body: RejectBody, ctx=Depends(require("decide"))):
        """Reject a run waiting for approval, with a reason."""
        who, role = ctx
        run = get_run_or_404(run_id)
        check_duties(who, role, "reject", run)
        try:
            run = orch.reject(run_id, who.username, body.reason)
        except (InvalidTransition, CutoverError) as exc:
            raise HTTPException(409, str(exc)) from None
        audit(who, role, "rejected", run_id, reason=body.reason, config_hash=run["config_hash"])
        return run_view(run)

    @app.post("/api/runs/{run_id}/rollback")
    def rollback(run_id: str, body: ConfirmBody, ctx=Depends(require("decide"))):
        """Roll back a cut-over run (send the run id as `confirm`)."""
        who, role = ctx
        run = get_run_or_404(run_id)
        if body.confirm != run_id:
            raise HTTPException(400, "confirm must be the run id, retyped")
        try:
            run = orch.rollback(run_id, who.username)
        except (InvalidTransition, CutoverError) as exc:
            raise HTTPException(409, str(exc)) from None
        audit(who, role, "rolled_back", run_id, load_run_id=run["load_run_id"], config_hash=run["config_hash"])
        return run_view(run)

    @app.get("/api/audit")
    def get_audit(run_id: str | None = None, _=Depends(require("read"))):
        """The audit log, optionally for one run."""
        return store.audit(run_id)

    # ------------------------------------------------------------ admin

    @app.get("/api/admin/users")
    def list_users(_=Depends(require("admin"))):
        """Users and their roles."""
        return auth.list_users()

    @app.post("/api/admin/users", status_code=201)
    def create_user(body: NewUserBody, ctx=Depends(require("admin"))):
        """Create a user."""
        who, role = ctx
        try:
            auth.create_user(body.username, body.password, body.roles)
        except AuthError as exc:
            raise HTTPException(400, str(exc)) from None
        audit(who, role, "user_created", username=body.username, roles=sorted(body.roles))
        return auth.get_user(body.username)

    @app.patch("/api/admin/users/{username}")
    def update_user(username: str, body: UpdateUserBody, ctx=Depends(require("admin"))):
        """Change a user's roles, password or disabled flag."""
        who, role = ctx
        try:
            auth.update_user(username, roles=body.roles, disabled=body.disabled, password=body.password)
        except AuthError as exc:
            raise HTTPException(400, str(exc)) from None
        audit(who, role, "user_updated", username=username, roles=body.roles, disabled=body.disabled,
              password_changed=body.password is not None)
        return auth.get_user(username)

    @app.post("/api/admin/users/{username}/tokens", status_code=201)
    def create_token(username: str, body: NewTokenBody, ctx=Depends(require("admin"))):
        """Create an API token for a user (shown once)."""
        who, role = ctx
        if not auth.get_user(username):
            raise HTTPException(404, f"no user {username}")
        ttl = body.expires_in_days * 86400 if body.expires_in_days else None
        token = auth.create_token(username, body.name, ttl_s=ttl)
        audit(who, role, "token_created", username=username, name=body.name, expires_in_days=body.expires_in_days)
        return {"token": token, "note": "shown once; store it now"}

    @app.get("/api/admin/tokens")
    def list_tokens(_=Depends(require("admin"))):
        """API tokens (never the secrets)."""
        return auth.list_tokens()

    @app.delete("/api/admin/tokens/{token_id}")
    def revoke_token(token_id: str, ctx=Depends(require("admin"))):
        """Revoke an API token."""
        who, role = ctx
        if not auth.revoke_token(token_id):
            raise HTTPException(404, "no such active token")
        audit(who, role, "token_revoked", token_id=token_id)
        return {"ok": True}

    @app.get("/api/admin/settings")
    def get_settings(_=Depends(require("admin"))):
        """Install settings: separation of duties, and which roles may reveal tagged values."""
        return auth.get_settings()

    @app.put("/api/admin/settings")
    def put_settings(body: SettingsBody, ctx=Depends(require("admin"))):
        """Change an install setting."""
        who, role = ctx
        before = auth.get_settings()
        changes = body.model_dump(exclude_none=True)
        if not changes:
            raise HTTPException(400, "nothing to change")
        try:
            for key, value in changes.items():
                auth.set_setting(key, value)
        except AuthError as exc:
            raise HTTPException(400, str(exc)) from None
        after = auth.get_settings()
        audit(who, role, "settings_changed", **{k: {"from": before[k], "to": after[k]} for k in changes})
        return after

    def connection_slot(name: str):
        if name == writer_setup.SLOT.name:
            return writer_setup.SLOT
        if name not in connections.SLOTS:
            raise HTTPException(404, f"no connection {name!r}")
        return connections.SLOTS[name]

    @app.get("/api/admin/connections")
    def list_connections(_=Depends(require("admin"))):
        """The database connections and where each points, never with passwords."""
        return [connections.describe(s) for s in connections.SLOTS.values()] + [writer_setup.describe()]

    @app.put("/api/admin/connections/{name}")
    def put_connection(name: str, body: ConnectionBody, ctx=Depends(require("admin"))):
        """Save a connection to the project's .env (a blank password keeps the saved one; audited)."""
        who, role = ctx
        slot = connection_slot(name)
        values = body.model_dump(exclude_none=True)
        try:
            saved = writer_setup.save(values) if slot is writer_setup.SLOT else connections.save(slot, values)
        except (connections.ConnectionDetailsError, EnvFileError, psycopg.ProgrammingError) as exc:
            raise HTTPException(400, str(exc)) from None
        audit(who, role, "connection_changed", connection=name,
              **{k: saved.get(k) for k in ("host", "port", "database", "user")})
        return saved

    @app.post("/api/admin/connections/{name}/test")
    def test_connection(name: str, body: ConnectionBody | None = None, _=Depends(require("admin"))):
        """Try a connection, the form's values or the saved ones: does it connect, and is a read-only
        role really read-only. Nothing is saved."""
        slot = connection_slot(name)
        values = body.model_dump(exclude_none=True) if body else None
        try:
            database = source_of(configs_dir / f"{settings.project().get('config', 'migration')}.toml")[1]
            result = writer_setup.test(values) if slot is writer_setup.SLOT else connections.test(
                slot, values, database=database if slot.kind == "mongodb" else None)
        except (connections.ConnectionDetailsError, psycopg.ProgrammingError) as exc:
            return {"ok": False, "message": str(exc)}
        if not values:  # a test of the saved connection: Setup's checklist goes by its result
            record_test(name, result)
        return result

    @app.put("/api/setup/source")
    def put_source(body: SourceBody, ctx=Depends(require("admin"))):
        """Switch the project's source between PostgreSQL and MongoDB: rewrites only the [source] table of
        its checker config. Switching kind clears the saved source login, and either source's last Test."""
        who, role = ctx
        name = settings.project().get("config", "migration")
        try:
            path = config_edit.config_path(configs_dir, name)
            old_kind = source_of(path)[0]
            diff = config_edit.set_source(path, body.kind, body.database)
        except config_edit.ConfigEditError as exc:
            audit(who, role, "source_change_rejected", config=name, kind=body.kind, reason=str(exc))
            raise HTTPException(400, str(exc)) from None
        cleared = []
        if old_kind != body.kind:
            slot = connections.SLOTS["source_mongodb" if old_kind == "mongodb" else "source"]
            connections.clear(slot)
            cleared.append(slot.name)
        auth.forget_connection_tests(["source", "source_mongodb"])
        from amigo.checker.config import load_config

        try:
            load_config(path)
            config_error = None
        except (ValueError, OSError) as exc:  # tables written for the other kind of source
            config_error = str(exc)[:300]
        kind, database = source_of(path)
        audit(who, role, "source_changed", config=name, kind=kind, database=database, cleared_login=cleared, diff=diff)
        return {"config": name, "kind": kind, "database": database, "cleared_login": cleared,
                "config_error": config_error, "diff": diff}

    @app.get("/api/admin/endpoints")
    def list_endpoints(_=Depends(require("admin"))):
        """Model endpoints from the models file (never keys)."""
        cfg = load_endpoints(models_path)
        return {"default_endpoint": cfg.default_endpoint,
                "endpoints": {n: {**e.model_dump(include=config_edit.ENDPOINT_FIELDS),
                                  "key_set": bool(e.api_key_env and os.environ.get(e.api_key_env))}
                              for n, e in cfg.endpoints.items()}}

    @app.post("/api/admin/endpoints/{name}/key")
    def set_endpoint_key(name: str, body: KeyBody, ctx=Depends(require("admin"))):
        """Save an endpoint's API key to the project's .env. It is never shown again (audited, without
        the key)."""
        who, role = ctx
        cfg = load_endpoints(models_path)
        if name not in cfg.endpoints:
            raise HTTPException(404, f"no endpoint {name!r}")
        env = cfg.endpoints[name].api_key_env
        if not env:
            env = "AMIGO_" + re.sub(r"[^A-Z0-9]", "_", name.upper()) + "_KEY"
            config_edit.update_endpoint(models_path, name, {"api_key_env": env})
        try:
            set_values(settings.PROJECT_ROOT / ".env", {env: body.key.strip()})
        except EnvFileError as exc:
            raise HTTPException(400, str(exc)) from None
        audit(who, role, "endpoint_key_set", endpoint=name, env=env)
        return {"endpoint": name, "api_key_env": env, "key_set": True}

    @app.post("/api/admin/endpoints/{name}/test")
    def test_endpoint(name: str, _=Depends(require("admin"))):
        """Send the endpoint one short request: does it answer, and can it make tool calls."""
        cfg = load_endpoints(models_path)
        if name not in cfg.endpoints:
            raise HTTPException(404, f"no endpoint {name!r}")
        ep = cfg.endpoints[name]
        result = probe(ep, client_factory or OpenAICompatibleClient)
        auth.mark_model_tested(name, {"model": ep.model, "base_url": ep.base_url} if result["ok"] else None)
        return result

    @app.put("/api/admin/default-endpoint")
    def set_default_endpoint(body: DefaultEndpointBody, ctx=Depends(require("admin"))):
        """Choose the endpoint new runs use unless they pick another (audited)."""
        who, role = ctx
        try:
            diff = config_edit.set_default_endpoint(models_path, body.name)
        except config_edit.ConfigEditError as exc:
            raise HTTPException(400, str(exc)) from None
        audit(who, role, "endpoint_updated", endpoint=body.name, diff=diff)
        return {"default_endpoint": body.name}

    @app.put("/api/admin/endpoints/{name}")
    def put_endpoint(name: str, changes: dict, ctx=Depends(require("admin"))):
        """Change or add a model endpoint (validated, audited with a diff)."""
        who, role = ctx
        changes.pop("key_set", None)  # read-only: the listing says whether the key is set
        try:
            diff = config_edit.update_endpoint(models_path, name, changes)
        except config_edit.ConfigEditError as exc:
            audit(who, role, "endpoint_edit_rejected", endpoint=name, reason=str(exc))
            raise HTTPException(400, str(exc)) from None
        audit(who, role, "endpoint_updated", endpoint=name, diff=diff)
        return {"endpoint": name, "diff": diff}

    @app.get("/api/admin/column-tags")
    def column_tags(config: str = "demo", _=Depends(require("admin"))):
        """Which columns of a checker config are tagged sensitive."""
        from amigo.checker.config import load_config

        try:
            cfg = load_config(config_edit.config_path(configs_dir, config))
        except config_edit.ConfigEditError as exc:
            raise HTTPException(404, str(exc)) from None
        return [{"table": t.name, "column": c.name, "sensitive": c.sensitive, "key": c.name == t.key}
                for t in cfg.tables for c in t.columns]

    @app.put("/api/admin/column-tags")
    def put_column_tag(body: ColumnTagBody, ctx=Depends(require("admin"))):
        """Tag or untag a column as sensitive."""
        who, role = ctx
        try:
            path = config_edit.config_path(configs_dir, body.config)
            before = contracts.status(store, path, approved_task(path))
            diff = config_edit.set_column_tag(path, body.table, body.column, body.sensitive)
        except config_edit.ConfigEditError as exc:
            audit(who, role, "column_tag_rejected", config=body.config, table=body.table, column=body.column,
                  reason=str(exc))
            raise HTTPException(400, str(exc)) from None
        # Adding a tag only hides more from models: an approved contract stays approved (a new record, via
        # "tags"). Removing one changes what models may see: the contract needs an approver again.
        if before["approved"] and body.sensitive and diff:
            latest = store.latest_approval(str(path.resolve()))
            contracts.record(store, path, latest["task_path"], who.username, via="tags",
                             requested_by=latest["requested_by"], answers=latest["answers"])
        approval = contracts.status(store, path, approved_task(path))
        audit(who, role, "column_tag_changed", config=body.config, table=body.table, column=body.column,
              sensitive=body.sensitive, diff=diff, contract_approved=approval["approved"])
        return {"diff": diff, "approval": approval}

    # ------------------------------------------------------------ the UI (same origin)

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    def api_not_found(rest: str):
        raise HTTPException(404, f"no API route /api/{rest}")

    if ui_dist.is_dir():
        @app.get("/{path:path}", include_in_schema=False)
        def ui(path: str):
            file = (ui_dist / path).resolve()
            if path and file.is_file() and file.is_relative_to(ui_dist.resolve()):
                return FileResponse(file)
            return FileResponse(ui_dist / "index.html")  # SPA routes

    return app


# ============================================================ ledger reads (amigo_reader)


def _ledger_chunks(db: str, engine_run_id: str) -> list[dict]:
    with connect_reader(db) as conn:
        try:
            cur = conn.execute(
                "SELECT table_name, seq, lo, hi, status, source_rows, loaded_rows, rejected_rows, source_hash, "
                "target_hash, worker, started_at, finished_at, error, failure FROM amigo_meta.chunks "
                "WHERE run_id = %s ORDER BY table_name, seq", (engine_run_id,))
        except psycopg.errors.UndefinedTable:
            return []
        cols = [d.name for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def _engine_stats(db: str, engine_run_ids: list[str]) -> dict[str, dict]:
    if not engine_run_ids:
        return {}
    try:
        with connect_reader(db) as conn:
            rows = conn.execute(
                """
                SELECT c.run_id, count(*), count(*) FILTER (WHERE c.status = 'done'),
                       sum(c.loaded_rows) FILTER (WHERE c.status = 'done'),
                       (r.report ->> 'checks_passed')::int, (r.report ->> 'checks_total')::int
                FROM amigo_meta.chunks c JOIN amigo_meta.runs r USING (run_id)
                WHERE c.run_id = ANY(%s)
                GROUP BY c.run_id, r.report
                """, (engine_run_ids,)).fetchall()
    except psycopg.errors.UndefinedTable:
        return {}
    return {r[0]: {"chunks_total": r[1], "chunks_done": r[2], "rows_moved": int(r[3] or 0),
                   "checks_passed": r[4], "checks_total": r[5]} for r in rows}


def _estimated_rows(tables: list[str], dsn: str | None = None) -> dict[str, int]:
    """Planner estimates (pg_class.reltuples): instant, good enough for a form. A partitioned
    table has no rows of its own, so its estimate is the sum over its partitions."""
    try:
        with psycopg.connect(dsn or settings.source_dsn(), connect_timeout=5) as conn:
            return {t: max(0, int(n or 0)) for t, n in conn.execute(
                "SELECT t, coalesce("
                "  (SELECT sum(greatest(c.reltuples, 0)) FROM pg_partition_tree(to_regclass(t)) p "
                "   JOIN pg_class c ON c.oid = p.relid WHERE c.relkind = 'r' AND p.relid <> to_regclass(t)), "
                "  (SELECT greatest(reltuples, 0) FROM pg_class WHERE oid = to_regclass(t))) "
                "FROM unnest(%s::text[]) AS t WHERE to_regclass(t) IS NOT NULL", (tables,)).fetchall()}
    except (psycopg.Error, RuntimeError):  # unreachable, or not set up yet: the form shows no estimate
        return {}


def _ledger_report(engine_run_id: str) -> dict | None:
    with connect_reader("target") as conn:
        row = conn.execute("SELECT report FROM amigo_meta.runs WHERE run_id = %s", (engine_run_id,)).fetchone()
    return row[0] if row else None
