#!/usr/bin/env bash
# Package check: build the wheel with the UI inside, install it into a fresh virtualenv
# outside this checkout, create a project with `amigo init`, serve it, and check that the
# UI and the API answer. No databases needed. With --docker, do the same with the image.
#   scripts/check_package.sh            # wheel
#   scripts/check_package.sh --docker   # Docker image (needs Docker)
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
REPO=$PWD; WORK=$(mktemp -d); PORT=8798; fails=0; PID=""
ok()  { printf "PASS  %s\n" "$1"; }
bad() { printf "FAIL  %s\n" "$1"; fails=$((fails + 1)); }
cleanup() { [ -n "$PID" ] && kill "$PID" 2>/dev/null; [ -n "${CID:-}" ] && docker rm -f "$CID" >/dev/null 2>&1; rm -rf "$WORK"; }
trap cleanup EXIT
wait_up() { for _ in $(seq 1 60); do curl -s -o /dev/null "http://127.0.0.1:$PORT/api/me" && return 0; sleep 1; done; return 1; }
probe() {
  wait_up || { bad "server answers on port $PORT"; return; }
  [ "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/")" = 200 ] && curl -s "http://127.0.0.1:$PORT/" | grep -q "<title>Amigo" \
    && ok "the built UI is served" || bad "the built UI is served"
  [ "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/api/me")" = 401 ] \
    && ok "the API answers (401 without a session)" || bad "the API answers (401 without a session)"
}

if [ "${1:-}" = "--docker" ]; then
  echo "== Docker image"
  docker build -q -t amigo-migrate:check . >/dev/null && ok "image builds" || { bad "image builds"; exit 1; }
  chmod 777 "$WORK"
  docker run --rm -v "$WORK:/project" amigo-migrate:check amigo init . >/dev/null \
    && [ -f "$WORK/amigo.toml" ] && ok "amigo init in the container writes a project" || bad "amigo init in the container"
  CID=$(docker run -d -p "$PORT:8000" -v "$WORK:/project" -v amigo-check-data:/data amigo-migrate:check)
  probe
  for _ in $(seq 1 30); do [ "$(docker inspect -f '{{.State.Health.Status}}' "$CID")" = healthy ] && break; sleep 2; done
  [ "$(docker inspect -f '{{.State.Health.Status}}' "$CID")" = healthy ] && ok "container is healthy" || bad "container is healthy"
  docker exec "$CID" test -f /data/amigo.sqlite && ok "state database is on the /data volume" || bad "state database on /data"
  docker volume rm -f amigo-check-data >/dev/null 2>&1
else
  echo "== Wheel"
  [ -f frontend/dist/index.html ] || (cd frontend && npm run build --silent) || { bad "UI builds"; exit 1; }
  AMIGO_REQUIRE_UI=1 uv build -q --wheel --out-dir "$WORK/dist" && ok "wheel builds with the UI" || { bad "wheel builds"; exit 1; }
  uv export --frozen --no-dev --no-hashes --no-emit-project -q -o "$WORK/constraints.txt"
  uv venv -q -p 3.12 "$WORK/venv" && VIRTUAL_ENV="$WORK/venv" uv pip install -q -c "$WORK/constraints.txt" "$WORK"/dist/*.whl \
    && ok "wheel installs into a fresh virtualenv" || { bad "wheel installs"; exit 1; }
  cd "$WORK" || exit 1
  [ "$(venv/bin/amigo --version)" = "amigo $(cd "$REPO" && uv run --locked python -c 'import amigo; print(amigo.__version__)' 2>/dev/null)" ] \
    && ok "amigo --version" || bad "amigo --version"
  venv/bin/amigo init proj >/dev/null && [ -f proj/configs/migration.toml ] && ok "amigo init writes a project" || bad "amigo init"
  (cd proj && exec ../venv/bin/amigo serve --port "$PORT" >"$WORK/serve.log" 2>&1) & PID=$!
  probe
  [ -f proj/amigo.sqlite ] && ok "state database is in the project folder" || bad "state database is in the project folder"
fi

echo
if (( fails == 0 )); then echo "PACKAGE CHECK: PASS"; else echo "PACKAGE CHECK: FAIL ($fails)"; exit 1; fi
