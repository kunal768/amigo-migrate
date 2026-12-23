"""A stub OpenAI-compatible model server, for tests and the M4 gate only.

It answers every chat completion with fenced SQL taken from the hand-written
transforms in tests/planted_bugs/. Under /draft/<mode>/v1 it answers as the contract drafter instead,
with tests/fixtures/draft_demo.json: mode `valid`; `invalid` (a draft that never validates); or `retry`
(invalid first, valid once the prompt says the draft did not validate). Under /ddl/<mode>/v1 it answers as the
target DDL drafter, with tests/fixtures/ddl_demo.json, in the same three modes. With --script, it plays a sequence of
answers, one per request (e.g. a planted bug first, then the correct SQL),
and repeats the last one after that.

Reachable only through tests/fixtures/models_stub.toml; configs/models.toml
must never point at it (a test checks this).

    uv run python scripts/stub_model.py --port 11555 \\
        --script bug1_null_email_dropped.customers.sql,correct
"""

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BUGS = Path(__file__).resolve().parent.parent / "tests" / "planted_bugs"
SABOTAGE = "bug1_null_email_dropped.customers.sql"  # drops customers with no email
TABLES = ("customers", "orders")
DRAFT = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "draft_demo.json"
DDL = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "ddl_demo.json"


def draft_answer(mode: str, users: list[str]) -> str:
    """The drafter's answer for /draft/<mode>/: valid, or broken in ways validation must catch (a column
    with no `why` and an unknown type, a table the source doesn't have)."""
    data = json.loads(DRAFT.read_text())
    retried = bool(users) and "did not validate" in users[-1]
    if mode == "invalid" or (mode == "retry" and not retried):
        column = data["tables"][0]["columns"][1]
        del column["why"]
        column["type"] = "string"
        data["tables"][1]["source_table"] = "legacy.no_such_table"
    return "Here is the draft.\n```json\n" + json.dumps(data, indent=1) + "\n```"


def ddl_answer(mode: str, users: list[str]) -> str:
    """The DDL drafter's answer for /ddl/<mode>/: valid, or broken in ways the checks must catch (a DROP, a
    schema-qualified name, a missing table)."""
    data = json.loads(DDL.read_text())
    retried = bool(users) and "did not validate" in users[-1]
    if mode == "invalid" or (mode == "retry" and not retried):
        data["schema_sql"] = data["schema_sql"].split("CREATE TABLE orders")[0] + "DROP TABLE IF EXISTS app.orders;\n"
    return "Here is the DDL.\n```json\n" + json.dumps(data, indent=1) + "\n```"


def _as_model_writes_it(path: Path) -> str:
    """The transform without the test annotations (comment lines)."""
    lines = [ln for ln in path.read_text().splitlines() if not ln.lstrip().startswith("--")]
    return "\n".join(ln.split("  --")[0].rstrip() for ln in lines).strip()


def answer_for(step: str) -> str:
    """'correct' or a planted-bug file name: fenced SQL for every table."""
    files = {t: BUGS / f"correct.{t}.sql" for t in TABLES}
    if step != "correct":
        files[step.split(".")[-2]] = BUGS / step
    return "\n".join(f"```sql\n-- table: {t}\n{_as_model_writes_it(files[t])}\n```" for t in TABLES)


def make_server(port: int, script: list[str]) -> ThreadingHTTPServer:
    lock, calls = threading.Lock(), {"n": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
            users = [m.get("content") or "" for m in body.get("messages", []) if m.get("role") == "user"]
            if self.path.startswith("/draft/"):
                content = draft_answer(self.path.split("/")[2], users)
            elif self.path.startswith("/ddl/"):
                content = ddl_answer(self.path.split("/")[2], users)
            elif self.path.startswith("/sabotage/"):
                # Sabotage demo: decided per request from the prompt itself, so it is
                # stateless and works for any number of runs at once.
                step = SABOTAGE if users and "Attempt 1." in users[-1] else "correct"
            else:
                with lock:
                    step = script[min(calls["n"], len(script) - 1)]
                    calls["n"] += 1
            if not self.path.startswith(("/draft/", "/ddl/")):
                content = answer_for(step)
            prompt_chars = sum(len(m.get("content") or "") for m in body.get("messages", []))
            time.sleep(0.8)  # behave like a (fast) model, so durations look plausible
            payload = {"model": body.get("model", "stub"), "choices": [{"finish_reason": "stop", "message": {
                "role": "assistant", "content": content}}],
                "usage": {"prompt_tokens": prompt_chars // 4, "completion_tokens": 300}}
            data = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=11555)
    ap.add_argument("--script", default="correct", help="comma-separated: 'correct' or planted-bug file names")
    args = ap.parse_args()
    print(f"stub model on http://127.0.0.1:{args.port}/v1", flush=True)
    make_server(args.port, args.script.split(",")).serve_forever()
