#!/usr/bin/env bash
# API check (the M4 gate in PLAN.md), with curl against a real server: an approver approves the
# contract (amigo contract approve; runs refuse an unapproved one), an operator starts a run, an
# approver approves it and the cutover happens; it rolls back. A viewer can't
# start runs, an operator can't approve, and with separation of duties on the
# user who started a run can't approve it. Every action is in the audit log.
#
# Uses the stub model (scripts/stub_model.py) through the test-only endpoint
# config tests/fixtures/models_stub.toml, a scratch state DB, and resets the
# development target before and after.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
set -a
# shellcheck source=/dev/null
source .env
set +a

PORT=8765; STUB_PORT=11555; API="http://127.0.0.1:$PORT/api"
WORK=$(mktemp -d); export AMIGO_STATE_DB="$WORK/state.sqlite" AMIGO_MODELS_FILE="tests/fixtures/models_stub.toml"
fails=0
ok()   { printf "PASS  %s\n" "$1"; }
bad()  { printf "FAIL  %s\n" "$1"; fails=$((fails + 1)); }
check() { if [ "$2" = "$3" ]; then ok "$1 ($2)"; else bad "$1 (got $2, want $3)"; fi; }
json()  { python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }
reset_target() { uv run python -c "from tests.test_orchestrator import reset_target; from amigo.checker.config import load_config; reset_target(load_config('configs/demo.toml'))"; }
live_orders() { psql "$TARGET_READ_DSN" -XAtc "select count(*) from app.orders"; }
cleanup() { kill $STUB_PID $API_PID 2>/dev/null; wait 2>/dev/null; reset_target; rm -rf "$WORK"; }

echo "== setup: reset target, stub model (bug 1 first, then correct), API server"
reset_target
uv run python scripts/stub_model.py --port $STUB_PORT \
  --script bug1_null_email_dropped.customers.sql,correct >/dev/null 2>&1 & STUB_PID=$!
uv run amigo serve --port $PORT >"$WORK/server.log" 2>&1 & API_PID=$!
trap cleanup EXIT
for _ in $(seq 1 100); do curl -s -o /dev/null "$API/me" && break; sleep 0.1; done
AMIGO_BOOT_PW="admin-password-123" uv run amigo admin create-user --username ada --role admin --password-env AMIGO_BOOT_PW

echo; echo "== admin logs in (cookie session) and creates users and API tokens"
JAR="$WORK/jar"
check "admin login" "$(curl -s -o /dev/null -w '%{http_code}' -c "$JAR" -H 'content-type: application/json' \
  -d '{"username":"ada","password":"admin-password-123"}' "$API/auth/login")" 200
check "cookie POST without X-Amigo-Request is refused (CSRF)" "$(curl -s -o /dev/null -w '%{http_code}' -b "$JAR" \
  -H 'content-type: application/json' -d '{"username":"x","password":"password12","roles":["viewer"]}' "$API/admin/users")" 403
admin() { curl -s -b "$JAR" -H 'X-Amigo-Request: 1' -H 'content-type: application/json' "$@"; }
for spec in "oscar:operator" "april:approver" "vera:viewer" "solo:operator,approver"; do
  user=${spec%%:*}; roles=$(python3 -c "import json; print(json.dumps('${spec#*:}'.split(',')))")
  admin -o /dev/null -d "{\"username\":\"$user\",\"password\":\"password-$user\",\"roles\":$roles}" "$API/admin/users"
  printf -v "TOKEN_$user" '%s' "$(admin -d '{"name":"gate"}' "$API/admin/users/$user/tokens" | json 'd["token"]')"  # bash 3.2: no assoc arrays
done
check "separation of duties is on" "$(admin "$API/admin/settings" | json 'd["separation_of_duties"]')" True
as() { local var="TOKEN_$1"; shift; curl -s -H "Authorization: Bearer ${!var}" -H 'content-type: application/json' "$@"; }

echo; echo "== contract approval (runs use only an approved contract)"
check "a run of the unapproved contract is refused" \
  "$(as solo -o /dev/null -w '%{http_code}' -d '{"config":"demo","endpoint":"stub"}' "$API/runs")" 422
AMIGO_GATE_PW="password-april" uv run amigo contract approve demo --user april --password-env AMIGO_GATE_PW >/dev/null
check "april (approver) approves configs/demo.toml" "$?" 0

echo; echo "== runs"
check "viewer can't start a run" "$(as vera -o /dev/null -w '%{http_code}' -d '{"config":"demo"}' "$API/runs")" 403
RUN=$(as solo -d '{"config":"demo","endpoint":"stub"}' "$API/runs" | json 'd["id"]')
echo "      solo (operator + approver) started $RUN"
for _ in $(seq 1 300); do
  STATE=$(as vera "$API/runs/$RUN" | json 'd["state"]'); [[ $STATE == AWAITING_APPROVAL || $STATE == FAILED ]] && break; sleep 1
done
check "run reaches AWAITING_APPROVAL (attempt 2, after bug 1 was caught)" "$STATE" AWAITING_APPROVAL
check "attempts" "$(as vera "$API/runs/$RUN" | json 'd["attempt"]')" 2
HASH=$(as vera "$API/runs/$RUN" | json 'd["config_hash"]'); echo "      config hash $HASH"
check "live app untouched before approval" "$(live_orders)" 0
check "SSE stream ends with the run waiting for approval" \
  "$(as vera -N "$API/runs/$RUN/events" | grep -c '"to": "AWAITING_APPROVAL"')" 1

echo; echo "== decisions"
check "operator can't approve" "$(as oscar -o /dev/null -w '%{http_code}' -d "{\"confirm\":\"$RUN\"}" "$API/runs/$RUN/approve")" 403
check "the user who started it can't approve (separation of duties)" \
  "$(as solo -o /dev/null -w '%{http_code}' -d "{\"confirm\":\"$RUN\"}" "$API/runs/$RUN/approve")" 403
check "approver approves: cutover" "$(as april -d "{\"confirm\":\"$RUN\"}" "$API/runs/$RUN/approve" | json 'd["state"]')" DONE
# The expected size comes from the source, so the gate passes at any seed scale (CI uses 0.1).
SOURCE_ORDERS=$(psql "$SOURCE_DSN" -XAtc "select count(*) from legacy.orders")
ORDERS=$(live_orders); if (( ORDERS > SOURCE_ORDERS * 9 / 10 && ORDERS <= SOURCE_ORDERS )); then
  ok "live app.orders after cutover ($ORDERS of $SOURCE_ORDERS source rows)"
else bad "live app.orders after cutover ($ORDERS of $SOURCE_ORDERS source rows)"; fi
uv run amigo verify --config configs/demo.toml --schema app --quarantine-table amigo_meta.rejected_rows \
  >"$WORK/verify.json" 2>"$WORK/verify.err"
VERIFY_RC=$?  # right away: amigo verify exits 1 when a check fails and 2 when it refuses
check "amigo verify passes on the live schema after cutover: $(tail -1 "$WORK/verify.err")" "$VERIFY_RC" 0
check "final report passed" "$(as vera "$API/runs/$RUN/report" | json 'd["report"]["passed"]')" True
check "approver rolls back" "$(as april -d "{\"confirm\":\"$RUN\"}" "$API/runs/$RUN/rollback" | json 'd["state"]')" ROLLED_BACK
check "live app.orders after rollback" "$(live_orders)" 0

echo; echo "== audit log"
as vera "$API/audit" > "$WORK/audit.json"
if ! python3 - "$WORK/audit.json" "$RUN" "$HASH" <<'PY'
import json, sys
audit, run, h = json.load(open(sys.argv[1])), sys.argv[2], sys.argv[3]
for a in reversed(audit):
    print(f"      {a['ts'][11:23]}  {a['user']:<9} {a['role']:<26} {a['action']:<15} {a['run_id'] or ''}")
need = {("contract_approved", "april", "approver"), ("run_started", "solo", "operator"), ("approved", "april", "approver"), ("rolled_back", "april", "approver"),
        ("user_created", "ada", "admin"), ("token_created", "ada", "admin"), ("login", "ada", "admin"),
        ("denied", "vera", "viewer"), ("denied", "oscar", "operator"), ("denied", "solo", "approver")}
have = {(a["action"], a["user"], a["role"]) for a in audit}
missing = need - have
hashes = {a["detail"].get("config_hash") for a in audit if a["run_id"] == run and a["action"] in ("run_started", "approved", "rolled_back")}
print(("PASS" if not missing else "FAIL") + f"  every action audited with user and role {'' if not missing else missing}")
print(("PASS" if hashes == {h} else "FAIL") + f"  config hash recorded on run_started, approved, rolled_back ({len(hashes)} distinct)")
sys.exit(1 if missing or hashes != {h} else 0)
PY
then fails=$((fails + 1)); fi

echo
if (( fails == 0 )); then echo "API CHECK: PASS"; else echo "API CHECK: FAIL ($fails)"; exit 1; fi
