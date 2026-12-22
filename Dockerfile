# Amigo's server and CLI, with the web UI built in.
#   docker build -t amigo-migrate .
#   docker run -p 8000:8000 -v "$PWD:/project" -v amigo-data:/data amigo-migrate
# Mount a project folder (amigo init) at /project; its .env holds the connection
# strings. Runs, events and the audit log live in /data (a volume).

FROM node:22-slim AS ui
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund --loglevel=error
COPY frontend/ ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS wheel
WORKDIR /src
COPY pyproject.toml uv.lock README.md LICENSE hatch_build.py ./
COPY amigo/ amigo/
COPY --from=ui /src/frontend/dist frontend/dist
RUN AMIGO_REQUIRE_UI=1 uv build --wheel --out-dir /dist \
 && uv export --frozen --no-dev --all-extras --no-hashes --no-emit-project -o /dist/constraints.txt

FROM python:3.12-slim
RUN useradd --create-home --uid 10001 amigo && mkdir /project /data && chown amigo /project /data
COPY --from=wheel /dist /tmp/dist
RUN pip install --no-cache-dir -c /tmp/dist/constraints.txt "$(ls /tmp/dist/*.whl)[mongodb]" && rm -rf /tmp/dist
USER amigo
WORKDIR /project
ENV AMIGO_PROJECT=/project AMIGO_STATE_DB=/data/amigo.sqlite PYTHONUNBUFFERED=1
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=6 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/').status == 200 else 1)"
CMD ["amigo", "serve", "--host", "0.0.0.0", "--port", "8000"]
