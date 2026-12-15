import { mkdirSync, writeFileSync } from "node:fs"
import { expect, test } from "@playwright/test"
import { login } from "./helpers"

// A synthetic 10,000-chunk run (API responses intercepted in the browser), then
// 10,000 chunk updates streamed at 1,000 per second as ~250 ms batches, the way
// the engine sends them. Measures first paint and frame times.
//
// First paint is the median of three page loads. It must stay under 300 ms on
// local runs and make e2e. CI sets AMIGO_BENCH_FIRST_PAINT=report: shared runners
// render pages several times slower and vary a lot from run to run, so CI only
// records it (in the job summary). The frame-time budget is asserted everywhere.
const FIRST_PAINT_MS = 300
const FIRST_PAINT_REPORT_ONLY = process.env.AMIGO_BENCH_FIRST_PAINT === "report"
const LOADS = 3
const FRAME_P95_MS = 33
// Written before the assertions, so CI's job summary gets the numbers on a failure too.
const RESULT = new URL("../.bench/result.json", import.meta.url)
test("chunk grid: 10,000 chunks, live updates stay smooth", async ({ page }) => {
  await login(page, "vera")
  const N = 10_000
  const runId = "mig-synthetic10k"
  const chunks = Array.from({ length: N }, (_, i) => ({
    table_name: "orders", seq: i, lo: i * 100, hi: (i + 1) * 100, status: "pending", source_rows: 100, loaded_rows: null,
    rejected_rows: null, source_hash: null, target_hash: null, worker: null, finished_at: null, error: null, failure: null,
  }))
  const run = {
    id: runId, state: "LOADING", attempt: 1, max_attempts: 3, endpoint: "stub", locality: "internal", policy: "masked",
    use_tools: 0, dry_run: 0, model: "stub", config_name: "synthetic 10k", config_hash: "f".repeat(64), started_by: "oscar",
    created_at: new Date().toISOString(), updated_at: new Date().toISOString(), tokens: 0, cost_usd: 0, wall_seconds: 0,
    failure_reason: null, failure_detail: null, load_run_id: "run-syn", sample_run_ids: [], sensitive_columns: {},
    interrupted: false, budgets: null,
  }
  await page.route(`**/api/runs/${runId}`, (r) => r.fulfill({ json: run }))
  await page.route(`**/api/runs/${runId}/chunks`, (r) =>
    r.fulfill({ json: [{ engine_run_id: "run-syn", db: "target", mode: "full", chunks }] }))
  await page.route(`**/api/runs/${runId}/report`, (r) => r.fulfill({ json: { report: null } }))
  await page.route(`**/api/runs/${runId}/events**`, (r) =>
    r.fulfill({ status: 200, headers: { "content-type": "text/event-stream" }, body: ": synthetic\n\n" }))
  await page.addInitScript(() => { (window as any).__AMIGO_TEST__ = true })

  const t0 = Date.now()
  // First paint of the grid, from DOMContentLoaded, on each of three loads; the streaming test uses the last one.
  const loads: number[] = []
  for (let i = 0; i < LOADS; i++) {
    await page.goto(`/runs/${runId}`)
    await expect(page.getByTestId("chunk-grid-orders")).toBeVisible()
    await page.waitForFunction(() => performance.getEntriesByName("amigo-grid-painted-orders").length > 0)
    loads.push(await page.evaluate(() => {
      const nav = performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming
      return performance.getEntriesByName("amigo-grid-painted-orders")[0].startTime - nav.domContentLoadedEventEnd
    }))
  }
  const firstPaintMs = [...loads].sort((a, b) => a - b)[Math.floor(LOADS / 2)]
  // First paint of the grid after the chunk data arrived: measured in the page.
  const firstPaint = await page.evaluate(async () => {
    const before = performance.now()
    ;(window as any).__amigoGrid([{ table: "orders", seq: 0, status: "pending" }])
    await new Promise((r) => requestAnimationFrame(() => r(null)))
    return performance.now() - before
  })

  // Stream 10,000 updates at 1,000/s: 40 batches of 250, one every 250 ms; record every frame.
  const frames: number[] = await page.evaluate(async (n) => {
    const times: number[] = []
    let last = performance.now()
    let running = true
    const tick = (t: number) => { times.push(t - last); last = t; if (running) requestAnimationFrame(tick) }
    requestAnimationFrame(tick)
    const push = (window as any).__amigoGrid
    for (let b = 0; b < n / 250; b++) {
      const batch = []
      for (let i = b * 250; i < (b + 1) * 250; i++) {
        batch.push({ table: "orders", seq: i, status: i % 997 === 0 ? "failed" : "running" })
        if (i >= 250) batch.push({ table: "orders", seq: i - 250, status: (i - 250) % 997 === 0 ? "failed" : "done" })
      }
      push(batch)
      await new Promise((r) => setTimeout(r, 250))
    }
    running = false
    return times.slice(2)
  }, N)
  frames.sort((a, b) => a - b)
  const p95 = frames[Math.floor(frames.length * 0.95)]
  const summary = await page.getByTestId("chunk-summary").innerText()
  console.log(JSON.stringify({ chunks: N, firstPaintMs: loads.map(Math.round), firstPaintMedianMs: Math.round(firstPaintMs),
    updateFrameMs: firstPaint.toFixed(1), frames: frames.length, p50: frames[Math.floor(frames.length / 2)].toFixed(1), p95: p95.toFixed(1),
    max: frames[frames.length - 1].toFixed(1), wallMs: Date.now() - t0, summary }))
  mkdirSync(new URL(".", RESULT), { recursive: true })
  writeFileSync(RESULT, JSON.stringify({ chunks: N, firstPaintMs: Math.round(firstPaintMs), firstPaintLoadsMs: loads.map(Math.round),
    firstPaintBudgetMs: FIRST_PAINT_MS, firstPaintReportOnly: FIRST_PAINT_REPORT_ONLY,
    frameP95Ms: Number(p95.toFixed(1)), frameP95BudgetMs: FRAME_P95_MS, frames: frames.length }))
  if (!FIRST_PAINT_REPORT_ONLY) expect(firstPaintMs).toBeLessThan(FIRST_PAINT_MS)
  expect(p95).toBeLessThan(FRAME_P95_MS)
  // Expected end state: the last 250 still running, every 997th chunk failed, the rest done.
  const failed = Array.from({ length: N }, (_, i) => i).filter((i) => i % 997 === 0).length
  const running = 250 - Array.from({ length: 250 }, (_, k) => N - 250 + k).filter((i) => i % 997 === 0).length
  const done = N - failed - running
  await expect(page.getByTestId("chunk-summary")).toHaveText(
    `${done.toLocaleString("en-US")} done, ${failed} failed, ${running} running of 10,000`)
})
