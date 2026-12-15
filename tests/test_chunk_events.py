"""Chunk status changes reach the event log in batches (~4 per second), never
one event per chunk, so a 10,000-chunk run writes a bounded number of events."""

import math
import time

import psycopg
import pytest

from amigo import settings
from amigo.engine.runner import ChunkBatcher, load
from tests import scale

REPO = settings.REPO_ROOT
BUGS = REPO / "tests" / "planted_bugs"


def test_batcher_coalesces_and_keeps_the_latest_status():
    events = []
    with ChunkBatcher(events.append, "run-x", "full", interval_s=60) as batch:  # no timed flush in this test
        for seq in range(10_000):
            batch.update("orders", seq, "running", worker="w1")
            batch.update("orders", seq, "done", worker="w1")
    assert len(events) == 1  # flushed once on exit
    updates = events[0]["updates"]
    assert len(updates) == 10_000 and {u["status"] for u in updates} == {"done"}
    assert [u["seq"] for u in updates] == list(range(10_000))  # sorted, every chunk present


def test_batcher_flushes_on_its_interval():
    events = []
    with ChunkBatcher(events.append, "run-x", "full", interval_s=0.05) as batch:
        for seq in range(40):
            batch.update("orders", seq, "done")
            time.sleep(0.01)
    assert 3 <= len(events) <= 40 / 5 + 3
    assert sorted(u["seq"] for e in events for u in e["updates"]) == list(range(40))


def reset_staging() -> None:
    """A full load in staging leaves a `loaded` run that (correctly) blocks the next one."""
    with psycopg.connect(settings.staging_dsn()) as conn:
        conn.execute("DROP SCHEMA IF EXISTS app_next CASCADE")
        conn.execute("DROP SCHEMA IF EXISTS amigo_meta CASCADE")
        conn.commit()


@pytest.fixture
def clean_staging():
    reset_staging()
    yield
    reset_staging()


def test_a_10000_chunk_run_writes_a_bounded_number_of_chunk_events(tmp_path, clean_staging):
    config = tmp_path / "demo_10k.toml"
    text = (REPO / "configs" / "demo.toml").read_text().replace('"../seed/', f'"{REPO}/seed/')
    # 100 rows per chunk at full size; scaled with the seed so this stays a 10,000-chunk run.
    chunk_rows = max(1, round(100 * scale.SCALE))
    text = text.replace('sample = "edges"    # child: first, middle and last chunks only',
                        f'sample = "edges"    # child: first, middle and last chunks only\nchunk_rows = {chunk_rows}')
    config.write_text(text)
    events = []
    started = time.monotonic()
    summary = load(config, {t: (BUGS / f"correct.{t}.sql").read_text() for t in ("customers", "orders")},
                   db="staging", mode="full", workers=4, on_event=events.append)
    seconds = time.monotonic() - started
    total = sum(summary.chunks.values())
    assert summary.status == "loaded" and total >= 10_000, summary.chunks

    batches = [e for e in events if e["type"] == "chunks"]
    assert not [e for e in events if e["type"] == "chunk"], "no per-chunk events any more"
    bound = math.ceil(seconds / 0.25) + 4  # one per 250 ms window, plus edge flushes
    assert len(batches) <= bound, (len(batches), bound, seconds)
    assert len(batches) < total / 20  # ...which is far fewer than one per chunk
    final = {}
    for b in batches:
        for u in b["updates"]:
            final[(u["table"], u["seq"])] = u["status"]
    assert len(final) == total and set(final.values()) == {"done"}  # every chunk reported, ending done
    assert any(u["status"] == "running" for b in batches for u in b["updates"])  # claims are reported too


