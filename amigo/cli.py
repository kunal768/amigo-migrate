"""`amigo` command line.

`amigo run` starts an orchestrated run (the agent writes the transforms).
`amigo verify` runs only the checker, against a migration another tool loaded.
The engine commands (load, finalize, abandon, cutover, discard-prev) drive the
chunk engine directly with hand-written transforms. `resume`, `rollback` and
`status` accept either kind of id: `mig-...` is an orchestrator run, `run-...`
an engine run.
"""

import argparse
import json
import os
import re
import sys
from dataclasses import asdict
from pathlib import Path

from amigo import __version__
from amigo.engine.connections import DESTINATIONS


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        _project_defaults(args)
        return COMMANDS[args.command](args)
    except Exception as exc:
        # Connection, config and refusal errors are the user's to fix: one line and a hint. A traceback is
        # for --debug (or AMIGO_DEBUG=1), and for anything else, which is a bug in Amigo.
        message = None if args.debug or os.environ.get("AMIGO_DEBUG") == "1" else known_error(exc)
        if message is None:
            raise
        print(f"amigo {args.command}: {message}", file=sys.stderr)
        return 2


def known_error(exc: Exception) -> str | None:
    """One line (and a hint) for an error a user can fix, or None for one that needs a traceback."""
    import tomllib

    import psycopg
    import pydantic

    from amigo.agent.budget import BudgetExceeded
    from amigo.checker.verify import VerifyRefused
    from amigo.contracts import NotApproved
    from amigo.cutover import CutoverError
    from amigo.ddl_review import NoContract
    from amigo.drafter import DraftError
    from amigo.drafts import DraftRefused
    from amigo.engine.runner import EngineError
    from amigo.engine.transform import TransformError
    from amigo.models.base import ModelError
    from amigo.orchestrator.runner import RunRefused
    from amigo.orchestrator.states import InvalidTransition
    from amigo.profile import ProfileError
    from amigo.review import ReviewError

    first = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
    if isinstance(exc, psycopg.OperationalError):
        return (f"couldn't connect to a database: {first}. Check the connection strings in .env (or on the Setup "
                "page) and that the databases are running: docker compose up -d --wait")
    if isinstance(exc, psycopg.errors.InsufficientPrivilege):
        return f"the database refused: {first}. Check the role's grants (docs/security.md)."
    if isinstance(exc, pydantic.ValidationError):
        return f"invalid config: {first}: {exc.errors()[0]['msg'] if exc.errors() else ''}. See docs/config.md."
    if isinstance(exc, tomllib.TOMLDecodeError):
        return f"a TOML file doesn't parse: {first}"
    if isinstance(exc, FileNotFoundError):
        return f"no such file: {exc.filename or first}"
    if isinstance(exc, (EngineError, CutoverError, RunRefused, VerifyRefused, TransformError, InvalidTransition,
                        ProfileError, DraftError, DraftRefused, ReviewError, NoContract, NotApproved)):
        return first + (". amigo status <run_id> shows a run." if isinstance(exc, (EngineError, CutoverError)) else "")
    if isinstance(exc, (BudgetExceeded, ModelError)):
        return f"{type(exc).__name__}: {first}"
    if isinstance(exc, RuntimeError) and " is not set" in first:  # settings: a connection string is missing
        return f"{first}. Set it in the project's .env, or connect the database on the Setup page."
    return None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="amigo", description="Chunked, verified data migrations.")
    parser.add_argument("--version", action="version", version=f"amigo {__version__}")
    parser.add_argument("--debug", action="store_true",
                        help="show a traceback for every error (also AMIGO_DEBUG=1)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="create a project folder: amigo.toml, a checker config, a task and a .env template")
    p.add_argument("folder", nargs="?", default=".", help="where to create it (default: the current folder)")
    p.add_argument("--name", help="project name (default: the folder's name)")

    p = sub.add_parser("serve", help="run the API (and the built UI) on one origin")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)

    p = sub.add_parser("admin", help="local administration (needs access to the state database)")
    admin = p.add_subparsers(dest="admin_command", required=True)
    cu = admin.add_parser("create-user", help="create a user; the first admin is created this way")
    cu.add_argument("--username", required=True)
    cu.add_argument("--role", action="append", required=True, choices=["viewer", "operator", "approver", "admin"])
    cu.add_argument("--password-env", help="read the password from this environment variable (else prompt)")
    st = admin.add_parser("settings", help="show the install's settings, or change one (audited)")
    st.add_argument("--separation-of-duties", choices=["on", "off"],
                    help="off lets the person who started a run approve it (one-person installs)")
    st.add_argument("--reveal-roles", metavar="ROLES",
                    help="comma-separated roles allowed to reveal raw values of tagged columns, one sample row at a "
                         "time and audited; 'none' for nobody (the default)")
    st.add_argument("--profile-top-values", choices=["on", "off"],
                    help="on: source profiles list the top values of low-cardinality columns (never tagged or "
                         "personal-looking ones), and may then go to internal model endpoints only (default off)")

    p = sub.add_parser("profile", help="profile the source: counts, NULL rates, keys, likely foreign keys (no model)",
                       description="Profile the source through its read-only login and save the JSON profile in "
                                   "the project's profiles/ folder. Holds no raw values unless an admin turned on "
                                   "profile-top-values. By default the source is the project's checker config's.")
    p.add_argument("--config", dest="profile_config",
                   help="checker config file whose source to profile (default: the project's)")
    p.add_argument("--schema", action="append", metavar="SCHEMA", help="a Postgres source schema (repeatable)")
    p.add_argument("--mongodb", metavar="DATABASE", help="a MongoDB source database, instead of Postgres")
    p.add_argument("--json", action="store_true", help="print the whole profile, not a summary")

    p = sub.add_parser("draft", help="a model drafts the migration contract (checker config and task) for review",
                       description="Profile the source, then ask a model endpoint to draft the whole contract: "
                                   "a checker config with a one-line why on every item, a task description for "
                                   "the transform model, and open questions. Writes configs/<name>.draft.toml "
                                   "and tasks/<name>.draft.md. A person reviews the draft before a run uses it.")
    p.add_argument("--goal", required=True, help='what to migrate, in plain English ("Move customers ... into app")')
    p.add_argument("--name", help="draft name (default: the source schema or database)")
    p.add_argument("--endpoint", help="model endpoint from the models file (default: its default_endpoint)")
    p.add_argument("--schema", metavar="SCHEMA", help="the Postgres source schema (default: the project config's)")
    p.add_argument("--mongodb", metavar="DATABASE", help="a MongoDB source database, instead of Postgres")
    p.add_argument("--target-schema", default="app", help="the live target schema (default app)")
    p.add_argument("--target-ddl", metavar="FOLDER",
                   help="folder with the target's schema.sql, indexes.sql and constraints.sql (default: the "
                        "project config's, when its live schema is --target-schema)")
    p.add_argument("--models", help="model endpoints (default: configs/models.toml in the project)")
    p.add_argument("--max-cost", type=float, default=2.0, help="drafting budget in USD (default 2.00)")
    p.add_argument("--force", action="store_true", help="replace an existing draft of that name")

    p = sub.add_parser("draft-ddl", help="a model drafts the target DDL of an approved contract, for an empty target",
                       description="For a target with no tables yet: ask a model endpoint to draft the CREATE TABLE, "
                                   "index and constraint statements an approved contract needs. They are checked "
                                   "(only table, type, index and constraint statements, unqualified names), built "
                                   "in a rolled-back scratch schema on staging, compared with the contract, and "
                                   "written to ddl/<name>.draft/. A person approves them with `amigo contract "
                                   "approve <name> --ddl` or on the Review screen.")
    p.add_argument("name", help="the approved contract: configs/<name>.toml")
    p.add_argument("--note", default="", help="anything the DDL should follow, in plain English")
    p.add_argument("--endpoint", help="model endpoint from the models file (default: its default_endpoint)")
    p.add_argument("--models", help="model endpoints (default: configs/models.toml in the project)")
    p.add_argument("--max-cost", type=float, default=1.0, help="drafting budget in USD (default 1.00)")
    p.add_argument("--force", action="store_true", help="replace a DDL draft waiting for review")

    p = sub.add_parser("run", help="start an orchestrated run: the agent writes the transforms")
    p.add_argument("--config", help="checker config (default: the project's, from amigo.toml)")
    p.add_argument("--task", help="task description (default: the project's, from amigo.toml)")
    p.add_argument("--models", help="model endpoints (default: configs/models.toml in the project)")
    p.add_argument("--endpoint", help="endpoint name from the models file (default: its default_endpoint)")
    p.add_argument("--policy", choices=["schema_only", "masked", "raw"], default="masked")
    p.add_argument("--max-attempts", type=int, default=3)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--dry-run", action="store_true", help="sample run only (staging); never touches the target")
    p.add_argument("--sabotage", action="store_true",
                   help="demo: the stub submits planted bug 1 on attempt 1 (stub endpoints only)")
    tools = p.add_mutually_exclusive_group()
    tools.add_argument("--tools", dest="use_tools", action="store_true", default=None,
                       help="use tool calls (overrides the endpoint's supports_tools)")
    tools.add_argument("--no-tools", dest="use_tools", action="store_false",
                       help="fenced-SQL fallback mode (overrides the endpoint's supports_tools)")

    p = sub.add_parser("load", help="start a new run with hand-written transforms")
    p.add_argument("--config", help="checker config (default: the project's, from amigo.toml)")
    p.add_argument("--transform", action="append", required=True, metavar="TABLE=PATH",
                   help="SQL file for one target table; repeat for each table")
    _add_db(p)
    p.add_argument("--mode", choices=["full", "sample"], default="full")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--run-id")

    p = sub.add_parser("resume", help="finish an interrupted run")
    p.add_argument("run_id")
    _add_db(p)
    p.add_argument("--workers", type=int)

    for name, help_ in [("finalize", "indexes, foreign keys and the full check (FINAL_CHECK)"),
                        ("abandon", "give up on an interrupted run"),
                        ("rollback", "swap the previous live schema back in"),
                        ("discard-prev", "drop the previous live schema, app_prev (asks you to retype the run id)"),
                        ("status", "show a run and its chunk counts")]:
        p = sub.add_parser(name, help=help_)
        p.add_argument("run_id")
        _add_db(p)

    p = sub.add_parser("reject", help="reject a verified full load: drop its app_next (needs an approver)",
                       description="Reject a run waiting for approval, as Reject on its run page does: you sign in "
                                   "as an Amigo user with the approver role, separation of duties applies, and the "
                                   "rejection (or the refusal) goes into the audit log. Works for an orchestrated "
                                   "run (mig-...) and for a verified `amigo load` (run-...).")
    p.add_argument("run_id")
    p.add_argument("--reason", required=True, help="why it is rejected (kept in the audit log)")
    _add_signin(p, "rejects")
    _add_db(p)

    p = sub.add_parser("verify", help="check a migration that another tool loaded (no agent, no engine)",
                       description="Run the checker against a target schema loaded by another tool. Both roles "
                                   "must be SELECT-only. Prints the JSON report; exit 0 if every check passed, "
                                   "1 if one failed, 2 if verify mode refused to run.")
    p.add_argument("--config", required=True, help="checker config: tables, column mapping, invariants")
    p.add_argument("--schema", required=True, help="target schema that holds the loaded tables")
    p.add_argument("--source-env", default="SOURCE_DSN",
                   help="environment variable that holds the source DSN (default SOURCE_DSN)")
    p.add_argument("--target-env", default="TARGET_READ_DSN",
                   help="environment variable that holds the target DSN (default TARGET_READ_DSN)")
    p.add_argument("--quarantine-table", metavar="SCHEMA.TABLE",
                   help="where the other tool put rows it set aside (columns table_name, source_key); "
                        "without it, nothing counts as quarantined")
    p.add_argument("--run-id", help="only quarantined rows with this run_id (the table then needs a run_id column); "
                                       "for an Amigo run (mig-...), the rows its load quarantined")
    p.add_argument("--output", type=Path, help="also write the JSON report to this file")

    p = sub.add_parser("prune", help="delete quarantined rows and chunk ledger rows of finished runs (audited)",
                       description="Delete the quarantined rows and chunk ledger rows of runs that failed, were "
                                   "abandoned, rejected, rolled back or cut over longer ago than --older-than. A run "
                                   "that is loading, loaded or waiting for approval is never touched. The run's own "
                                   "row, with its report, is kept.")
    p.add_argument("--older-than", required=True, metavar="AGE", help="such as 12h, 30d or 4w")
    p.add_argument("--dry-run", action="store_true", help="show what would be deleted, and delete nothing")
    _add_db(p)

    p = sub.add_parser("eval", help="measure how well a model endpoint writes transforms (dry runs on staging)",
                       description="Run an evaluation suite against one model endpoint: each task, several times, "
                                   "as dry runs that load a sample into staging and never touch the target. Prints "
                                   "pass rate, attempts, tokens, cost and time per task. A priced endpoint asks "
                                   "first and shows the expected cost.")
    p.add_argument("--endpoint", help="endpoint name from the models file (default: its default_endpoint)")
    p.add_argument("--suite", help="suite file (default: evals/<project name>.toml in the project)")
    p.add_argument("--models", help="model endpoints (default: configs/models.toml in the project)")
    p.add_argument("--task", action="append", dest="tasks", metavar="NAME", help="only this task; repeat for several")
    p.add_argument("--repeat", type=int, default=3, help="runs per task (default 3)")
    p.add_argument("--mode", choices=["tools", "fenced"],
                   help="tool calls or fenced SQL (default: tools when the endpoint supports them)")
    p.add_argument("--output", type=Path, help="also write the results (amigo-eval/1 JSON) to this file")
    p.add_argument("--yes", action="store_true", help="don't ask before running against a priced endpoint")
    p.add_argument("--list", action="store_true", help="list the suite's tasks and exit")

    p = sub.add_parser("bench", help="MigrationBench: grade a model on the bench datasets against hidden references",
                       description="Run MigrationBench (bench/README.md) for one model endpoint. transform track: the "
                                   "model writes transforms for the hidden reference contract. e2e track: the model "
                                   "drafts the contract from the goal, then writes transforms for its draft. Each run "
                                   "is graded by loading its transforms in full into staging and checking them "
                                   "against the reference. Writes one result file per dataset and track. A priced "
                                   "endpoint asks first and shows the expected cost.")
    p.add_argument("--model", required=True, metavar="ENDPOINT", help="endpoint name from the models file")
    p.add_argument("--task", action="append", dest="bench_tasks", metavar="DATASET",
                   help="only this dataset (demo-planted, pagila, chinook, pagila-mongo); repeat for several")
    p.add_argument("--track", choices=["transform", "e2e"], action="append", dest="tracks",
                   help="only this track (default: both)")
    p.add_argument("--runs", type=int, default=3, help="runs per dataset and track (default 3)")
    p.add_argument("--models", help="model endpoints (default: configs/models.toml in the project)")
    p.add_argument("--bench", type=Path, default=Path("bench"), help="the bench folder (default: ./bench)")
    p.add_argument("--out", type=Path, help="where result files go (default: <bench>/results)")
    p.add_argument("--yes", action="store_true", help="don't ask before running against a priced endpoint")

    p = sub.add_parser("contract", help="approve a contract (checker config and task), or show which are approved")
    contract = p.add_subparsers(dest="contract_command", required=True)
    ca = contract.add_parser(
        "approve", help="approve configs/<name>.toml with its task, as they are now (needs an approver)",
        description="Record configs/<name>.toml, its target DDL and tasks/<task>.md as approved, with their SHA-256 "
                    "hashes, as Approve on the Review screen does. A run refuses a contract whose files changed after "
                    "its latest approval. For a contract written by hand; a draft is approved on the Review screen.")
    ca.add_argument("name", help="the contract: configs/<name>.toml")
    ca.add_argument("--task", dest="contract_task", metavar="TASK", help="the task: tasks/<task>.md (default: the same name)")
    ca.add_argument("--ddl", action="store_true",
                    help="approve the target DDL of the approved contract instead: the draft in ddl/<name>.draft/ "
                         "(after its checks), or the files the contract names when there is no draft")
    _add_signin(ca, "approves")
    cs = contract.add_parser("status", help="which contracts in configs/ are approved and unchanged")
    cs.add_argument("name", nargs="?", help="one contract (default: every one)")

    p = sub.add_parser("cutover", help="swap the verified app_next in (needs an approver)",
                       description="Approve a run and cut it over, as Approve on its run page does: you sign in as "
                                   "an Amigo user with the approver role, separation of duties applies, and the "
                                   "approval (or the refusal) goes into the audit log. Works for an orchestrated run "
                                   "(mig-...) and for a verified `amigo load` (run-...).")
    p.add_argument("run_id")
    _add_signin(p, "approves")
    _add_db(p)

    return parser


def _project_defaults(args) -> None:
    """--config, --task and --models default to the project's (amigo.toml, configs/, tasks/)."""
    from amigo import settings

    for name, default in (("config", settings.default_config), ("task", settings.default_task),
                          ("models", settings.models_path)):
        if getattr(args, name, "") is None:
            setattr(args, name, str(default()))


def _add_signin(p: argparse.ArgumentParser, does: str) -> None:
    """The Amigo user who decides, signed in with a password: the CLI's twin of a session on the run page."""
    who = p.add_mutually_exclusive_group(required=True)
    who.add_argument("--user", help=f"your Amigo username; it needs the approver role, and is recorded as who {does}")
    if does == "approves":
        who.add_argument("--approved-by", dest="user", metavar="USER",
                         help="the same as --user (kept from earlier versions): the user signs in and is checked")
    p.add_argument("--password-env", help="read the password from this environment variable (else prompt)")


def _add_db(p: argparse.ArgumentParser) -> None:
    p.add_argument("--db", choices=DESTINATIONS, default="target")


def _progress(event: dict) -> None:
    if event["type"] == "chunks":
        for u in event["updates"]:
            mark = {"done": ".", "failed": "F", "error": "E"}.get(u["status"])
            if mark:
                print(mark, end="" if mark == "." else f"[{u['table']}#{u['seq']}]", file=sys.stderr, flush=True)
    else:
        print(f"\n{event}", file=sys.stderr, flush=True)


def _summary(summary) -> int:
    print(json.dumps(asdict(summary), indent=2))
    return 0 if summary.status in ("loaded", "verified", "cut_over", "rolled_back") else 1


def cmd_init(args) -> int:
    from amigo.project import InitError, init_project

    try:
        written = init_project(args.folder, args.name)
    except InitError as exc:
        print(f"amigo init: {exc}", file=sys.stderr)
        return 1
    folder = Path(args.folder).resolve()
    for path in written:
        print(f"  created {path.relative_to(folder)}")
    print(f"""
Next, in {folder}:
  1. cp .env.example .env, and fill in the connection strings (read-only roles for reading).
  2. Describe your tables in configs/migration.toml and the target's DDL in ddl/.
  3. Write every rule the config checks into tasks/migration.md.
  4. amigo serve, open http://127.0.0.1:8000 and create the first admin with the setup code it prints
     (there is no sign-up: this first admin adds everyone else on the Admin page)
  5. amigo run --dry-run   (a sample run in staging; the target isn't touched)""")
    return 0


def cmd_load(args) -> int:
    from amigo import contracts, settings
    from amigo.checker.config import load_config
    from amigo.engine.runner import load
    from amigo.orchestrator.store import Store

    transforms = {}
    for item in args.transform:
        table, _, path = item.partition("=")
        transforms[table] = Path(path).read_text()
    load_config(args.config)  # a broken config says so before the approval check
    try:  # a load uses an approved contract too; it has no task, so the config and its target DDL are checked
        contracts.require(Store(settings.state_db_path()), args.config, None)
    except contracts.NotApproved as exc:
        print(f"amigo load: refused: {exc}", file=sys.stderr)
        return 2
    return _summary(load(args.config, transforms, db=args.db, mode=args.mode, workers=args.workers,
                         run_id=args.run_id, on_event=_progress))


def cmd_serve(args) -> int:
    import logging

    import uvicorn

    from amigo.api.app import bind_warning, create_app

    if warning := bind_warning(args.host):
        logging.getLogger("amigo.api").warning(warning)
        print(f"WARNING: {warning}", file=sys.stderr)
    if hint := first_user_hint(args.host, args.port):
        print(hint, file=sys.stderr)
    uvicorn.run(create_app(), host=args.host, port=args.port)
    return 0


FIRST_USER_COMMAND = (
    "amigo admin create-user --username <you> --role admin --role operator --role approver --role viewer"
)


def first_user_hint(host: str = "127.0.0.1", port: int = 8000) -> str | None:
    """While no user exists: a new one-time setup code for the setup screen, and how to use it.

    There is no sign-up. The code is printed here, so only someone who can see the server's output (its
    terminal, or the container's logs) can create the first admin. Each start prints a new one.
    """
    from amigo import settings
    from amigo.auth import AuthStore

    code = AuthStore(settings.state_db_path()).new_setup_code()
    if code is None:
        return None
    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    return (f"No users yet. Open http://{shown}:{port} and enter this one-time setup code to create the first "
            f"admin:\n\n    {code}\n\nOr create it here instead:\n  {FIRST_USER_COMMAND}")


def cmd_admin(args) -> int:
    if args.admin_command == "settings":
        return _admin_settings(args)
    return _admin_create_user(args)


def _admin_settings(args) -> int:
    """The CLI twin of the Admin page's settings switch, audited the same way."""
    from amigo import settings
    from amigo.auth import AuthStore
    from amigo.orchestrator.store import Store

    auth = AuthStore(settings.state_db_path())
    if args.separation_of_duties is not None:
        before = auth.get_settings()["separation_of_duties"]
        after = args.separation_of_duties == "on"
        auth.set_setting("separation_of_duties", after)
        Store(settings.state_db_path()).add_audit("local-cli", "admin", "settings_changed", None,
                                                  {"separation_of_duties": {"from": before, "to": after}})
    if args.reveal_roles is not None:
        from amigo.auth import AuthError

        roles = [] if args.reveal_roles.strip() == "none" else [r.strip() for r in args.reveal_roles.split(",") if r.strip()]
        before = auth.get_settings()["reveal_roles"]
        try:
            auth.set_setting("reveal_roles", roles)
        except AuthError as exc:
            print(f"amigo admin settings: {exc}", file=sys.stderr)
            return 2
        Store(settings.state_db_path()).add_audit("local-cli", "admin", "settings_changed", None,
                                                  {"reveal_roles": {"from": before, "to": auth.get_settings()["reveal_roles"]}})
    if args.profile_top_values is not None:
        before = auth.get_settings()["profile_top_values"]
        after = args.profile_top_values == "on"
        auth.set_setting("profile_top_values", after)
        Store(settings.state_db_path()).add_audit("local-cli", "admin", "settings_changed", None,
                                                  {"profile_top_values": {"from": before, "to": after}})
    current = auth.get_settings()
    print(f"separation-of-duties: {'on' if current['separation_of_duties'] else 'off'}")
    print(f"reveal-roles: {', '.join(current['reveal_roles']) or 'none'}")
    print(f"profile-top-values: {'on' if current['profile_top_values'] else 'off'}")
    return 0


def _admin_create_user(args) -> int:
    import getpass
    import os

    from amigo import settings
    from amigo.auth import AuthError, AuthStore

    password = os.environ.get(args.password_env, "") if args.password_env else getpass.getpass("Password: ")
    try:
        AuthStore(settings.state_db_path()).create_user(args.username, password, args.role)
    except AuthError as exc:
        print(f"not created: {exc}", file=sys.stderr)
        return 1
    from amigo.orchestrator.store import Store

    Store(settings.state_db_path()).add_audit("local-cli", "admin", "user_created", None,
                                              {"username": args.username, "roles": sorted(args.role)})
    print(f"created {args.username} with roles {sorted(set(args.role))}")
    return 0


def _orchestrator():
    from amigo import settings
    from amigo.orchestrator.runner import Orchestrator
    from amigo.orchestrator.store import Store

    return Orchestrator(Store(settings.state_db_path()))


def _run_summary(run: dict) -> int:
    keys = ("id", "state", "attempt", "endpoint", "locality", "policy", "tokens", "cost_usd", "wall_seconds",
            "failure_reason", "failure_detail", "load_run_id")
    print(json.dumps({k: run[k] for k in keys}, indent=2))
    return 0 if run["state"] == "AWAITING_APPROVAL" else 1


def cmd_run(args) -> int:
    from amigo.orchestrator.runner import RunOptions, RunRefused

    orch = _orchestrator()
    try:
        run_id = orch.start(RunOptions(args.config, args.task, args.models, args.endpoint, args.policy,
                                       args.max_attempts, args.workers, args.use_tools, dry_run=args.dry_run,
                                       sabotage=args.sabotage))
    except RunRefused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    print(f"started {run_id}", file=sys.stderr)
    return _run_summary(orch.run(run_id))


def cmd_resume(args) -> int:
    if args.run_id.startswith("mig-"):
        return _run_summary(_orchestrator().run(args.run_id))
    from amigo.engine.runner import resume

    return _summary(resume(args.run_id, db=args.db, workers=args.workers, on_event=_progress))


def cmd_finalize(args) -> int:
    from amigo.engine.runner import finalize

    report = finalize(args.run_id, db=args.db)
    print(json.dumps({"run_id": args.run_id, "passed": report.passed, "checks_passed": report.checks_passed,
                      "checks_total": report.checks_total,
                      "failed": [c.name for c in report.failed()]}, indent=2))
    return 0 if report.passed else 1


def cmd_abandon(args) -> int:
    from amigo.engine.runner import abandon

    abandon(args.run_id, db=args.db)
    print(f"abandoned {args.run_id}")
    return 0


def cmd_contract(args) -> int:
    from amigo import contracts, settings
    from amigo.orchestrator.store import Store

    configs, tasks = settings.configs_dir(), settings.tasks_dir()
    if args.contract_command == "status":
        store = Store(settings.state_db_path())
        names = [args.name] if args.name else sorted(
            p.stem for p in configs.glob("*.toml") if p.stem != "models" and "." not in p.stem)
        for name in names:
            st = contracts.status(store, configs / f"{name}.toml")
            ddl = f", target DDL approved by {st['ddl_approved_by']}" if st.get("ddl_approved_by") else ""
            print(f"{name}: approved by {st['approved_by']} on {st['approved_at'][:16].replace('T', ' ')} UTC, "
                  f"task tasks/{st['task']}.md{ddl}" if st["approved"] else f"{name}: NOT APPROVED: {st['problem']}")
        return 0
    if args.ddl:
        return _approve_ddl(args, configs)
    config, task = configs / f"{args.name}.toml", tasks / f"{args.contract_task or args.name}.md"
    for path in (config, task):
        if not path.is_file():
            raise FileNotFoundError(2, "no such file", str(path))
    args.run_id = None
    if not (decider := _decider(args, "approve_contract", subject=f"contract:{args.name}")):
        return 1
    user, _, audit, _ = decider
    approval = contracts.record(Store(settings.state_db_path()), config, task, user, via="cli")
    audit("contract_approved", contract=args.name, task=task.stem, config_sha256=approval["config_sha256"],
          task_sha256=approval["task_sha256"], ddl_sha256=approval["ddl_sha256"])
    print(f"approved {args.name} with tasks/{task.name} (config sha256 {approval['config_sha256'][:12]}..., "
          f"task sha256 {approval['task_sha256'][:12]}...), by {user}")
    return 0


def _approve_ddl(args, configs: Path) -> int:
    from amigo import contracts, ddl_review, drafts, settings
    from amigo.orchestrator.store import Store
    from amigo.review import ReviewError

    store = Store(settings.state_db_path())
    config_path, cfg, _ = ddl_review.approved_contract(configs, store, args.name)
    args.run_id = None
    if not (decider := _decider(args, "approve_ddl", subject=f"ddl:{args.name}")):
        return 1
    user, role, audit, _ = decider
    draft = drafts.ddl_draft_paths(configs.parent, args.name)
    request = store.ddl_request(args.name) or {}
    if draft["schema_file"].is_file():
        if settings_sod() and request.get("requested_by") == user:
            store.add_audit(user, role, "denied", None, {"reason": "separation_of_duties", "attempted": "approve_ddl",
                                                         "contract": args.name, "via": "cli"})
            print(f"amigo contract: separation of duties: {user} asked for this DDL draft; another person approves it",
                  file=sys.stderr)
            return 1
        files = {k: p.read_text() for k, p in draft.items()}
        try:
            done = ddl_review.approve(configs, store, args.name, files, user)
        except ReviewError as exc:
            audit("approve_ddl_refused", contract=args.name, reason=str(exc), errors=exc.errors[:20])
            for e in exc.errors[:20]:
                print(f"  {e}", file=sys.stderr)
            raise
        approval, edited = done["approval"], done["edited_files"]
    else:  # DDL written by hand where the contract names it
        if contracts.ddl_missing(cfg):
            raise FileNotFoundError(2, "no DDL draft and no DDL files", str(draft["schema_file"].parent))
        files = {k: p.read_text() for k, p in ddl_review._targets(cfg).items()}
        if errors := ddl_review.check(cfg, files):
            audit("approve_ddl_refused", contract=args.name, reason="the DDL doesn't pass its checks", errors=errors[:20])
            for e in errors[:20]:
                print(f"  {e}", file=sys.stderr)
            raise ReviewError("the DDL doesn't pass its checks", errors)
        approval, edited = contracts.record_ddl(store, config_path, user, via="cli"), []
    audit("ddl_approved", contract=args.name, requested_by=request.get("requested_by"),
          ddl_sha256=approval["ddl_sha256"], contract_approval_id=approval["approval_id"], edited_files=edited)
    print(f"approved the target DDL of {args.name} (sha256 {approval['ddl_sha256'][:12]}...), by {user}")
    return 0


def settings_sod() -> bool:
    from amigo import settings
    from amigo.auth import AuthStore

    return AuthStore(settings.state_db_path()).get_settings()["separation_of_duties"]


def cmd_draft_ddl(args) -> int:
    from amigo import contracts, ddl_review, drafts, profile, settings
    from amigo.auth import AuthStore
    from amigo.drafter import DraftError
    from amigo.drafter.ddl import draft_ddl
    from amigo.models import load_endpoints
    from amigo.models.openai_compat import OpenAICompatibleClient
    from amigo.orchestrator.store import Store

    configs = settings.configs_dir()
    store = Store(settings.state_db_path())
    config_path, cfg, approval = ddl_review.approved_contract(configs, store, args.name)
    if not contracts.ddl_pending(store, config_path):
        raise drafts.DraftRefused(f"the target DDL of {args.name} is already approved")
    models = load_endpoints(args.models)
    endpoint = models.endpoints.get(args.endpoint or models.default_endpoint)
    if endpoint is None:
        raise drafts.DraftRefused(f"no endpoint {args.endpoint!r} in {args.models}")
    top = AuthStore(settings.state_db_path()).get_settings()["profile_top_values"]
    inputs = drafts.ddl_inputs(cfg, Path(approval["task_path"]).read_text(), approval["answers"] or {}, args.note,
                               profile.source_from_config(cfg), profile.hidden_columns(cfg), top)
    try:
        result = draft_ddl(inputs, OpenAICompatibleClient(endpoint), endpoint, check=drafts.ddl_check(inputs.tables),
                           max_cost_usd=args.max_cost)
    except DraftError as exc:
        store.add_audit("local-cli", "operator", "ddl_draft_failed", None,
                        {"contract": args.name, "endpoint": endpoint.name, "errors": exc.errors[:20], **exc.usage,
                         "via": "cli"})
        for e in exc.errors[:20]:
            print(f"  {e}", file=sys.stderr)
        raise
    paths = drafts.write_ddl_draft(result.files, configs.parent, args.name, force=args.force)
    store.set_ddl_request(args.name, "local-cli", endpoint.name, result.usage,
                          {"reasons": result.reasons, "open_questions": result.open_questions}, result.files)
    store.add_audit("local-cli", "operator", "ddl_drafted", None,
                    {"contract": args.name, "endpoint": endpoint.name, "attempts": result.attempts, **result.usage,
                     "via": "cli"})
    u = result.usage
    print(f"amigo draft-ddl: {len(inputs.tables)} tables, in {result.attempts} attempt(s); {u['input_tokens']} + "
          f"{u['output_tokens']} tokens, ${u['cost_usd']:.4f}.\n  {paths['schema_file'].parent}", file=sys.stderr)
    for q in result.open_questions:
        print(f"  open question: {q}", file=sys.stderr)
    print(f"Approve it on the Review screen or with `amigo contract approve {args.name} --ddl` before a run can use it.",
          file=sys.stderr)
    return 0


def _decider(args, attempted: str, subject: str | None = None):
    """Sign in as --user with a password and check they may decide on args.run_id, as the API does for the run
    page's Approve and Reject: the approver role ("decide"), and separation of duties for an orchestrated run.
    Every refusal is audited. Returns (user, role, audit, orchestrator run or None), or None after a refusal."""
    import getpass

    from amigo import settings
    from amigo.auth import AuthError, AuthStore, LoginBlocked
    from amigo.orchestrator.store import Store

    auth, store = AuthStore(settings.state_db_path()), Store(settings.state_db_path())
    client = "local-cli"
    password = os.environ.get(args.password_env, "") if args.password_env else getpass.getpass("Password: ")
    try:
        who, token = auth.login(args.user, password, client)
    except LoginBlocked as exc:
        store.add_audit(args.user, "-", "login_locked" if exc.newly_locked else "login_blocked", None,
                        {"reason": exc.reason, "client": client})
        print(f"amigo {args.command}: {exc.reason}", file=sys.stderr)
        return None
    except AuthError:
        store.add_audit(args.user, "-", "login_failed", None, {"client": client})
        print(f"amigo {args.command}: invalid username or password", file=sys.stderr)
        return None
    auth.revoke_token(auth.authenticate(token).token_id)  # one command, not a session
    roles = ",".join(sorted(who.roles))
    store.add_audit(who.username, roles, "login", None, {"client": client})
    role = who.acting_role("decide")
    if role is None:
        store.add_audit(who.username, roles, "denied", args.run_id,
                        {"permission": "decide", "command": f"amigo {args.command}", **({"subject": subject} if subject else {})})
        print(f"amigo {args.command}: requires the 'decide' permission (approver); {who.username} has "
              f"{sorted(who.roles)}", file=sys.stderr)
        return None
    run = _orchestrator().store.get_run(args.run_id) if (args.run_id or "").startswith("mig-") else None
    if run and auth.get_settings()["separation_of_duties"] and run["started_by"] == who.username:
        store.add_audit(who.username, role, "denied", args.run_id,
                        {"reason": "separation_of_duties", "attempted": attempted})
        print(f"amigo {args.command}: separation of duties: the user who started a run can't decide on it",
              file=sys.stderr)
        return None

    def audit(action: str, **detail) -> None:
        store.add_audit(who.username, role, action, args.run_id, {**detail, "via": "cli"})  # run_id None: a contract

    return who.username, role, audit, run


def cmd_reject(args) -> int:
    """The CLI twin of Reject on the run page: the same permission (approver), the same separation of duties,
    the same audit entries. A verified `amigo load` waits for this decision (or a cutover); a new load never
    clears it."""
    from amigo.cutover import reject

    if not (decider := _decider(args, "reject")):
        return 1
    user, _, audit, run = decider
    if run:
        run = _orchestrator().reject(args.run_id, user, args.reason)
        audit("rejected", reason=args.reason, config_hash=run["config_hash"])
    else:
        reject(args.run_id, db=args.db)
        audit("rejected", reason=args.reason, db=args.db)
    print(f"rejected {args.run_id}: its shadow schema is dropped, and a new load can start")
    return 0


def cmd_cutover(args) -> int:
    """The CLI twin of Approve on the run page: the same checks and audit entries, then the cutover."""
    from amigo.cutover import CutoverError, cutover
    from amigo.orchestrator.states import InvalidTransition

    if not (decider := _decider(args, "approve")):
        return 1
    user, _, audit, run = decider
    try:
        if run:
            run = _orchestrator().approve(args.run_id, user)
            load_run_id = run["load_run_id"]
        else:
            cutover(args.run_id, user, db=args.db)
            load_run_id = args.run_id
    except (InvalidTransition, CutoverError) as exc:
        audit("approve_refused", reason=str(exc), **({"config_hash": run["config_hash"]} if run else {"db": args.db}))
        raise
    audit("approved", load_run_id=load_run_id, **({"config_hash": run["config_hash"]} if run else {"db": args.db}))
    live, prev, shadow = _schema_names(load_run_id, args.db)
    after = f"the previous {live} is {prev}" if _schema_kept(prev, args.db) else f"the first {live}: the target had none, so there is no {prev}"
    print(f"cut over {args.run_id}: {shadow} is now {live}; {after} (approved by {user})")
    return 0


def _schema_names(run_id: str, db: str) -> tuple[str, str, str]:
    from amigo.cutover import schemas
    from amigo.engine import ledger
    from amigo.engine.connections import connect_reader

    with connect_reader(db) as conn:
        return schemas(ledger.get_run(conn, run_id))


def _schema_kept(prev: str, db: str) -> bool:
    """A cutover kept the earlier live schema aside as `prev` (a first cutover, into an empty target, didn't)."""
    from amigo.cutover import schema_exists
    from amigo.engine.connections import connect_reader

    with connect_reader(db) as conn:
        return schema_exists(conn, prev)


def cmd_rollback(args) -> int:
    from amigo.cutover import rollback

    run_id = args.run_id
    if run_id.startswith("mig-"):
        run = _orchestrator().store.get_run(run_id)
        if not run["load_run_id"]:
            print(f"{run_id} has no full load to roll back", file=sys.stderr)
            return 1
        run_id = run["load_run_id"]
    rollback(run_id, db=args.db)
    live, prev, _ = _schema_names(run_id, args.db)
    print(f"rolled back {args.run_id}: {prev} is {live} again")
    return 0


def cmd_discard_prev(args) -> int:
    from amigo.cutover import CutoverError, discard_prev

    _, prev, _ = _schema_names(args.run_id, args.db)
    print(f"This drops {prev} for good; run {args.run_id} can no longer be rolled back.", file=sys.stderr)
    typed = input("Retype the run id to confirm: ")
    try:
        discard_prev(args.run_id, typed, db=args.db)
    except CutoverError as exc:
        print(f"not dropped: {exc}", file=sys.stderr)
        return 1
    print(f"{prev} dropped")
    return 0


def cmd_verify(args) -> int:
    import os
    import uuid

    import psycopg

    import amigo.settings  # noqa: F401  (loads .env, like the other commands)
    from amigo.checker.config import load_config
    from amigo.checker.verify import Quarantine, VerifyRefused, verify

    dsns = {}
    for side, var in (("source", args.source_env), ("target", args.target_env)):
        if not os.environ.get(var):
            print(f"amigo verify: {var} is not set (the {side} DSN is read from it)", file=sys.stderr)
            return 2
        dsns[side] = os.environ[var]
    run_id = args.run_id
    if run_id and run_id.startswith("mig-"):  # an orchestrated run: its rows are under its load's run id
        from amigo import settings
        from amigo.orchestrator.store import Store
        from amigo.orchestrator.verification import load_run_id
        try:
            run_id = load_run_id(Store(settings.state_db_path()), run_id)
        except ValueError as exc:
            print(f"amigo verify: {exc}", file=sys.stderr)
            return 2
    try:
        report = verify(load_config(args.config), dsns["source"], dsns["target"], args.schema,
                        Quarantine(args.quarantine_table, run_id), report_id=f"verify-{uuid.uuid4().hex[:8]}")
    except VerifyRefused as exc:
        print(f"amigo verify: refused: {exc}", file=sys.stderr)
        return 2
    except psycopg.Error as exc:  # first line only: the rest can quote row values
        print(f"amigo verify: database error: {str(exc).strip().splitlines()[0]}", file=sys.stderr)
        return 2
    text = report.model_dump_json(indent=2)
    print(text)
    if args.output:
        args.output.write_text(text + "\n")
    failed = [f"{c.name} ({c.chunks_failed} of {c.chunks_checked} chunks)" if c.chunks_checked else c.name
              for c in report.failed()]
    print(f"amigo verify: {report.checks_passed}/{report.checks_total} checks passed"
          + (f"; failed: {', '.join(failed)}" if failed else ""), file=sys.stderr)
    return 0 if report.passed else 1


def cmd_prune(args) -> int:
    from amigo import settings
    from amigo.engine.connections import connect_writer
    from amigo.engine.prune import parse_age, prune
    from amigo.orchestrator.store import Store

    try:
        age = parse_age(args.older_than)
    except ValueError as exc:
        print(f"amigo prune: {exc}", file=sys.stderr)
        return 2
    with connect_writer(args.db) as conn:
        result = prune(conn, age, dry_run=args.dry_run)
    detail = {"db": args.db, "older_than": args.older_than, "chunks": result.chunks,
              "rejected_rows": result.rejected_rows, "runs": [asdict(r) for r in result.runs]}
    if not args.dry_run and result.runs:
        Store(settings.state_db_path()).add_audit("local-cli", "admin", "pruned", None, detail)
    print(json.dumps({"dry_run": args.dry_run, **detail}, indent=2))
    verb = "would delete" if args.dry_run else "deleted"
    print(f"amigo prune: {verb} {result.rejected_rows} quarantined rows and {result.chunks} ledger rows "
          f"from {len(result.runs)} finished runs on {args.db}", file=sys.stderr)
    return 0


def cmd_bench(args) -> int:
    from amigo.bench import TRACKS, estimate_cost, load_datasets
    from amigo.bench.runner import Bench, source_query
    from amigo.evaluation import priced
    from amigo.models import load_endpoints

    found = load_datasets(args.bench)
    chosen = args.bench_tasks or list(found)
    if unknown := sorted(set(chosen) - set(found)):
        print(f"amigo bench: no dataset {', '.join(unknown)} in {args.bench} (have {', '.join(found) or 'none'})",
              file=sys.stderr)
        return 2
    if args.runs < 1:
        print("amigo bench: --runs must be at least 1", file=sys.stderr)
        return 2
    tracks = args.tracks or list(TRACKS)
    ep = load_endpoints(args.models).endpoints.get(args.model)
    if ep is None:
        print(f"amigo bench: no endpoint {args.model!r} in {args.models}", file=sys.stderr)
        return 2
    plan = [(found[d], t) for d in chosen for t in tracks]
    print(f"amigo bench: {ep.name} ({ep.model}, {ep.locality}): {len(plan)} dataset/track pairs x {args.runs} runs",
          file=sys.stderr)
    if priced(ep):
        expected, at_most = estimate_cost(ep, [t for _, t in plan], args.runs)
        print(f"amigo bench: {ep.name} is a paid endpoint. Expected cost about ${expected:.2f}; at most "
              f"${at_most:.2f} if every run used its whole budget.", file=sys.stderr)
        if not args.yes:
            if not sys.stdin.isatty():
                print("amigo bench: not running without confirmation; pass --yes", file=sys.stderr)
                return 2
            if input("Run it? [y/N] ").strip().lower() not in ("y", "yes"):
                print("amigo bench: cancelled", file=sys.stderr)
                return 1
    orch = _orchestrator()
    bench = Bench(orch.store, args.models, query=source_query())
    out = args.out or args.bench / "results"
    for dataset, track in plan:
        orch.store.add_audit("local-cli", "operator", "bench_started", None, {
            "dataset": dataset.name, "track": track, "endpoint": ep.name, "runs": args.runs})

        def progress(index: int, r: dict, d=dataset.name, t=track) -> None:
            print(f"  {d} {t} {index}/{args.runs}: {r['outcome']}{' (' + ', '.join(r['failure_kinds']) + ')' if r['failure_kinds'] else ''}"
                  f", {r['attempts']} attempt(s), {r['tokens']['input'] + r['tokens']['output']} tokens, "
                  f"${r['cost_usd']:.4f}, {r['wall_seconds']}s", file=sys.stderr)

        path, result = bench.run(dataset, track, ep.name, args.runs, out, on_run=progress)
        s = result["summary"]
        print(f"{dataset.name:<14} {track:<10} pass@1 {s['pass_at_1']}  pass@3 {s['pass_at_3']}  "
              f"${s['cost_usd']:.4f}  {s['wall_seconds']}s  -> {path}")
    return 0


def cmd_eval(args) -> int:
    from amigo import settings
    from amigo.evaluation import estimate_cost, load_suite, make_plan, priced
    from amigo.evaluation.runner import run_plan
    from amigo.models import load_endpoints

    suite_path = Path(args.suite) if args.suite else settings.PROJECT_ROOT / "evals" / f"{settings.project()['name']}.toml"
    try:
        suite = load_suite(suite_path, settings.PROJECT_ROOT)
        plan = make_plan(suite, args.models, args.endpoint, args.mode, args.tasks, args.repeat)
    except (OSError, ValueError) as exc:
        print(f"amigo eval: {exc}", file=sys.stderr)
        return 2
    if args.list:
        for t in suite.tasks:
            print(f"{t.name:<26} {'repair' if t.start_from else 'write':<7} {t.description}")
        return 0
    ep = plan.endpoint
    print(f"amigo eval: suite {suite.suite.name}, {len(plan.tasks)} tasks x {plan.repeat} = {plan.runs} dry runs "
          f"on {ep.name} ({ep.model}, {plan.mode})", file=sys.stderr)
    if priced(ep):
        budget = load_endpoints(args.models).budgets.max_cost_usd
        cost = estimate_cost(plan, budget)
        print(f"amigo eval: {ep.name} is a paid endpoint. Expected cost about ${cost.expected_usd:.2f} at typical "
              f"token use; at most ${cost.at_most_usd:.2f} if every run used its ${budget:.2f} budget.",
              file=sys.stderr)
        if not args.yes:
            if not sys.stdin.isatty():
                print("amigo eval: not running without confirmation; pass --yes", file=sys.stderr)
                return 2
            if input("Run it? [y/N] ").strip().lower() not in ("y", "yes"):
                print("amigo eval: cancelled", file=sys.stderr)
                return 1
    orch = _orchestrator()
    orch.store.add_audit("local-cli", "operator", "eval_started", None, {
        "suite": suite.suite.name, "fingerprint": suite.fingerprint(), "endpoint": ep.name, "mode": plan.mode,
        "tasks": [t.name for t in plan.tasks], "repeat": plan.repeat})

    def progress(task: str, index: int, r: dict) -> None:
        print(f"  {task} {index}/{plan.repeat}: {r['outcome']} after {r['attempts']} attempt(s), "
              f"{r['tokens']['input'] + r['tokens']['output']} tokens, ${r['cost_usd']:.4f}, {r['wall_seconds']}s",
              file=sys.stderr)

    result = run_plan(plan, orch, orch.store, args.models, started_by="local-cli", on_run=progress)
    if args.output:
        args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(f"\n{'task':<26} {'passed':>8} {'1st try':>8} {'attempts':>9} {'tokens':>9} {'cost':>9}")
    for t in result["tasks"] + [{"name": "all", "summary": result["summary"]}]:
        s = t["summary"]
        rate = f"{s['passed']}/{s['counted']}"
        mean = f"{s['mean_attempts_when_passed']:.1f}" if s["mean_attempts_when_passed"] is not None else "-"
        print(f"{t['name']:<26} {rate:>8} {s['first_attempt_passes']:>8} {mean:>9} "
              f"{s['tokens']['input'] + s['tokens']['output']:>9} {'$' + format(s['cost_usd'], '.4f'):>9}")
    print(f"\nevaluation {result['id']}; results in the web UI under Evals"
          + (f" and in {args.output}" if args.output else ""), file=sys.stderr)
    return 0


def cmd_profile(args) -> int:
    from amigo import profile, settings
    from amigo.auth import AuthStore
    from amigo.checker.config import load_config
    from amigo.orchestrator.store import Store

    # The config gives the source (unless --schema or --mongodb does) and the tagged columns, which never
    # get top values. Without --config, the project's is used if there is one.
    path = args.profile_config or settings.default_config()
    needed = args.profile_config or not (args.schema or args.mongodb)
    cfg = load_config(path) if needed or Path(path).is_file() else None
    if args.mongodb:
        source = profile.ProfileSource("mongodb", database=args.mongodb)
    elif args.schema:
        source = profile.ProfileSource("postgres", schemas=args.schema)
    else:
        source = profile.source_from_config(cfg)
    top = AuthStore(settings.state_db_path()).get_settings()["profile_top_values"]
    result = profile.build_profile(source, top_values=top, hide=profile.hidden_columns(cfg))
    path = profile.save(result)
    Store(settings.state_db_path()).add_audit("local-cli", "operator", "profiled", None,
                                              {"profile": result["name"], "raw_values": result["raw_values"],
                                               "tables": len(result["tables"]), "via": "cli"})
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    sampled = [t["name"] for t in result["tables"] if t["sampled"]]
    print(f"amigo profile: {len(result['tables'])} tables of {result['name']} in {result['seconds']} s"
          + (f" ({len(sampled)} sampled: {', '.join(sampled)})" if sampled else "")
          + f"; {len(result['likely_foreign_keys'])} likely foreign keys, "
          f"{len(result['suggested_invariants'])} suggested invariants"
          + ("; top values included (profile-top-values is on)" if result["raw_values"] else "")
          + f". Saved to {path}", file=sys.stderr)
    return 0


def cmd_draft(args) -> int:
    from amigo import drafts, profile, settings
    from amigo.auth import AuthStore
    from amigo.checker.config import load_config
    from amigo.drafter import DraftError, draft
    from amigo.models import load_endpoints
    from amigo.models.openai_compat import OpenAICompatibleClient
    from amigo.orchestrator.store import Store

    project_cfg = load_config(settings.default_config()) if settings.default_config().is_file() else None
    if args.mongodb:
        source = profile.ProfileSource("mongodb", database=args.mongodb)
    elif args.schema:
        source = profile.ProfileSource("postgres", schemas=[args.schema])
    elif project_cfg:
        source = profile.source_from_config(project_cfg)
    else:
        raise drafts.DraftRefused("no source: name one with --schema or --mongodb")
    if args.target_ddl:
        ddl = drafts.ddl_from_folder(Path(args.target_ddl))
    elif project_cfg and project_cfg.live_schema == args.target_schema:
        ddl = {k: Path(getattr(project_cfg.target_ddl, k)) for k in drafts.DDL_FILES}
    elif drafts.target_is_empty(args.target_schema):
        ddl = {}  # the planned ddl/<name>/, drafted after the contract is approved
    else:
        raise drafts.DraftRefused(f"no target DDL for {args.target_schema}: pass --target-ddl FOLDER")
    models = load_endpoints(args.models)
    endpoint = models.endpoints.get(args.endpoint or models.default_endpoint)
    if endpoint is None:
        raise drafts.DraftRefused(f"no endpoint {args.endpoint!r} in {args.models}")
    name = args.name or re.sub(r"[^a-z0-9_]", "_", (source.database or source.schemas[0]).lower())
    configs_dir, tasks_dir = settings.configs_dir(), settings.tasks_dir()
    tagged = profile.hidden_columns(project_cfg) if project_cfg else set()
    top = AuthStore(settings.state_db_path()).get_settings()["profile_top_values"]
    store = Store(settings.state_db_path())
    planned = None if args.target_ddl else drafts.relative_ddl(drafts.planned_ddl(configs_dir.parent, name), configs_dir)
    inputs = drafts.gather(args.goal, source, args.target_schema, drafts.relative_ddl(ddl, configs_dir), tagged, top,
                           planned=planned)
    try:
        result = draft(inputs, OpenAICompatibleClient(endpoint), endpoint, max_cost_usd=args.max_cost)
    except DraftError as exc:
        store.add_audit("local-cli", "operator", "draft_failed", None,
                        {"name": name, "endpoint": endpoint.name, "errors": exc.errors[:20], **exc.usage, "via": "cli"})
        for e in exc.errors[:20]:
            print(f"  {e}", file=sys.stderr)
        raise
    config_path, task_path = drafts.write(result, name, configs_dir, tasks_dir,
                                          drafts.header(args.goal, endpoint, result), force=args.force)
    from amigo import review

    store.set_draft_request(name, "local-cli", args.goal, endpoint.name, result.usage,
                            review.drafted_contract(config_path))
    store.add_audit("local-cli", "operator", "drafted", None,
                    {"name": name, "endpoint": endpoint.name, "attempts": result.attempts,
                     "tables": len(result.config.tables), "open_questions": len(result.open_questions),
                     "forced_tags": result.forced_tags, **result.usage, "via": "cli"})
    u = result.usage
    print(f"amigo draft: {len(result.config.tables)} tables, {len(result.config.invariants)} invariants, "
          f"{len(result.open_questions)} open questions, in {result.attempts} attempt(s); "
          f"{u['input_tokens']} + {u['output_tokens']} tokens, ${u['cost_usd']:.4f}.\n"
          f"  {config_path}\n  {task_path}", file=sys.stderr)
    for q in result.open_questions:
        print(f"  open question: {q}", file=sys.stderr)
    print("Review and approve it on the Review screen (Contracts, in amigo serve) before a run can use it.",
          file=sys.stderr)
    return 0


def cmd_status(args) -> int:
    if args.run_id.startswith("mig-"):
        orch = _orchestrator()
        _run_summary(orch.store.get_run(args.run_id))
        for e in orch.store.events(args.run_id):
            if e["type"] != "chunks":
                print(f"{e['ts']}  {e['state']:<17} a{e['attempt']}  {e['type']:<16} {json.dumps(e['payload'])[:160]}")
        return 0
    return _engine_status(args)


def _engine_status(args) -> int:
    from amigo.engine import ledger
    from amigo.engine.connections import connect_reader

    with connect_reader(args.db) as conn:
        run = ledger.get_run(conn, args.run_id)
        counts = ledger.count_by_status(conn, args.run_id)
    print(json.dumps({"run_id": run.run_id, "mode": run.mode, "status": run.status, "chunks": counts}, indent=2))
    return 0


COMMANDS = {
    "init": cmd_init, "serve": cmd_serve, "admin": cmd_admin, "run": cmd_run, "load": cmd_load, "resume": cmd_resume, "finalize": cmd_finalize, "abandon": cmd_abandon, "reject": cmd_reject,
    "verify": cmd_verify, "prune": cmd_prune, "eval": cmd_eval, "bench": cmd_bench, "cutover": cmd_cutover, "rollback": cmd_rollback, "discard-prev": cmd_discard_prev, "status": cmd_status,
    "profile": cmd_profile, "draft": cmd_draft, "draft-ddl": cmd_draft_ddl, "contract": cmd_contract,
}

if __name__ == "__main__":
    raise SystemExit(main())
