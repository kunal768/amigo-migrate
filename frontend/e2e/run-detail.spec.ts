import { expect, test } from "@playwright/test"
import { login, openRun, seeds } from "./helpers"

const TIMELINE_TYPES = ["run_created", "state", "attempt_finished", "model_call", "malformed_call", "checks_failed", "final_check"]

test("the timeline shows no chunk events", async ({ page }) => {
  await login(page, "vera")
  await openRun(page, seeds().failed)
  const types = await page.getByTestId("timeline").locator("li[data-type]").evaluateAll((els) => els.map((e) => e.getAttribute("data-type")))
  expect(types.length).toBeGreaterThan(5)
  expect(types.filter((t) => !TIMELINE_TYPES.includes(t!))).toEqual([])
  expect(types).not.toContain("chunks")
})

test("grid keyboard: arrows move, F jumps to the next failed chunk, Enter opens it", async ({ page }) => {
  await login(page, "vera")
  await openRun(page, seeds().failed)
  const grid = page.getByTestId("chunk-grid-orders")
  await grid.focus()
  await expect(grid).toHaveAttribute("data-focus-seq", "0")
  await page.keyboard.press("ArrowRight")
  // A sample run loads the first, middle and last chunks, so "next" is the middle one (seq 50 of 101 at full size).
  const engineRuns = await (await page.request.get(`/api/runs/${seeds().failed}/chunks`)).json()
  const orderSeqs = engineRuns.at(-1).chunks.filter((c: { table_name: string }) => c.table_name === "orders").map((c: { seq: number }) => c.seq)
  await expect(grid).toHaveAttribute("data-focus-seq", String(orderSeqs[1]))
  await page.keyboard.press("ArrowLeft")
  await expect(grid).toHaveAttribute("data-focus-seq", "0")
  await page.keyboard.press("Home")
  await page.keyboard.press("f")
  const failedSeq = await grid.getAttribute("data-focus-seq")
  expect(failedSeq).not.toBeNull()
  await page.keyboard.press("Enter")
  const dialog = page.getByTestId("chunk-dialog")
  await expect(dialog).toBeVisible()
  await expect(dialog).toContainText(`chunk ${Number(failedSeq) + 1}`)
  await expect(dialog).toContainText(/failed/)
  await expect(dialog).toContainText("orders.content_hash") // attempt 2 of the seeded run rounds amounts
  // The summary is visible and has a polite live region.
  await page.keyboard.press("Escape")
  await expect(page.getByTestId("chunk-summary")).toContainText(/failed/)
  await expect(page.getByTestId("chunk-summary-live")).toHaveAttribute("aria-live", "polite")
})

test("actionable failure reason is shown at the top of the page", async ({ page }) => {
  await login(page, "vera")
  await openRun(page, seeds().tool_text)
  const banner = page.getByTestId("failure-banner")
  await expect(banner).toContainText("plain text")
  await expect(banner).toContainText("supports_tools = false")
  await expect(banner).toContainText("tool_calls_as_text")
})

test("approval panel is role-aware and respects separation of duties", async ({ browser }) => {
  const s = seeds()
  const as = async (user: string) => {
    const page = await (await browser.newContext()).newPage()
    await login(page, user)
    await openRun(page, s.awaiting)
    return page.getByTestId("approval-panel")
  }
  const solo = await as("solo") // started the run
  await expect(solo.getByTestId("sod-message")).toContainText("Another approver is needed")
  await expect(solo.getByRole("button", { name: /Approve/ })).toHaveCount(0)
  const oscar = await as("oscar") // operator only
  await expect(oscar.getByRole("button", { name: /Approve/ })).toBeDisabled()
  const april = await as("april")
  await expect(april.getByRole("button", { name: /Approve/ })).toBeEnabled()
  await april.page().keyboard.press("a")
  await expect(april.page().getByTestId("approve-dialog")).toBeVisible()
  await expect(april.page().getByRole("button", { name: "Approve the cutover" })).toBeDisabled() // until the id is retyped
})

test("tagged columns appear only as descriptions, with an explanation", async ({ page }) => {
  await login(page, "ada")
  await openRun(page, seeds().awaiting)
  await page.getByRole("tab", { name: "Sample 1" }).click()
  await page.getByTestId("chunk-grid-customers").focus()
  await page.keyboard.press("f")
  await page.keyboard.press("Enter")
  const dialog = page.getByTestId("chunk-dialog")
  await expect(dialog.getByTestId("sensitive-value").first()).toBeVisible()
  await expect(dialog.getByTestId("sensitive-value").first()).toContainText(/\[\d+ chars|\[null\]|\[empty\]/)
  await expect(dialog).not.toContainText(/\+1-555-\d{4}/)
})

test("the event stream reconnects and resumes without duplicates", async ({ page }) => {
  await login(page, "vera")
  let dropped = false
  // Drop the first stream connection after it starts; the client must reconnect with ?after=.
  await page.route("**/api/runs/*/events**", async (route) => {
    if (!dropped) {
      dropped = true
      await route.abort("connectionreset")
      return
    }
    await route.continue()
  })
  await page.goto(`/runs/${seeds().failed}`)
  await expect(page.getByTestId("stream-status")).toHaveAttribute("data-status", "reconnecting", { timeout: 5000 }).catch(() => undefined)
  await expect(page.getByTestId("stream-status")).toHaveAttribute("data-status", "ended", { timeout: 20_000 }) // caught up
  const idsOf = () => page.getByTestId("timeline").locator("li[data-id]").evaluateAll((els) => els.map((e) => e.getAttribute("data-id")))
  await expect.poll(async () => (await idsOf()).length).toBeGreaterThan(10) // the seeded run has 14 timeline events
  const afterDrop = await idsOf()
  expect(new Set(afterDrop).size).toBe(afterDrop.length) // no event shown twice
  await page.unroute("**/api/runs/*/events**")
  await page.reload()
  await expect(page.getByTestId("stream-status")).toHaveAttribute("data-status", "ended")
  expect(await idsOf()).toEqual(afterDrop) // and none missing
})

for (const size of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
  test(`nothing hides behind the approval bar (${size.width}px)`, async ({ page }) => {
    await page.setViewportSize(size)
    await login(page, "april")
    await openRun(page, seeds().awaiting)
    const barTop = async () => (await page.getByTestId("approval-panel").boundingBox())!.y
    // The last check row, scrolled into view, sits fully above the bar.
    const lastCheck = page.getByTestId("checks").locator("li").last()
    await lastCheck.evaluate((el) => el.scrollIntoView({ block: "end" }))
    const row = (await lastCheck.boundingBox())!
    expect(row.y).toBeGreaterThanOrEqual(0)
    expect(row.y + row.height).toBeLessThanOrEqual(await barTop() + 0.5)
    // Scrolled to the very bottom, every panel ends above the bar.
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight))
    const lowest = await page.locator("#main section").evaluateAll((els) => Math.max(...els.map((e) => e.getBoundingClientRect().bottom)))
    expect(lowest).toBeLessThanOrEqual(await barTop() + 0.5)
  })
}

test("pipeline shows each run's stage, accessibly", async ({ page }) => {
  await login(page, "vera")
  const s = seeds()
  const stages = async () => page.getByTestId("pipeline").locator("li").evaluateAll((els) =>
    els.map((e) => `${e.textContent!.split(":")[0].replace(/·.*/, "").trim()}=${e.getAttribute("data-status")}`))
  await openRun(page, s.awaiting)
  expect(await stages()).toEqual(["Plan=done", "Sample=done", "Load=done", "Final check=done", "Approval=current", "Cutover=todo"])
  await expect(page.getByTestId("pipeline").locator('[aria-current="step"]')).toContainText("Approval")
  await openRun(page, s.failed)
  expect(await stages()).toEqual(["Plan=done", "Sample=failed", "Load=todo", "Final check=todo", "Approval=todo", "Cutover=todo"])
  await expect(page.getByTestId("pipeline")).toContainText("Attempt 2 of 2")
  await openRun(page, s.tool_text)
  expect((await stages())[0]).toBe("Plan=failed")
  await openRun(page, s.dry)
  expect(await stages()).toEqual(["Plan=done", "Sample=done"])
  await openRun(page, s.rolled_back)
  expect((await stages()).slice(-2)).toEqual(["Cutover=done", "Rolled back=rolled_back"])
})

test("timeline groups events by attempt; earlier attempts start collapsed", async ({ page }) => {
  await login(page, "vera")
  await openRun(page, seeds().awaiting)
  const a1 = page.getByTestId("attempt-1")
  const a2 = page.getByTestId("attempt-2")
  await expect(a1.locator("summary")).toContainText("Attempt 1")
  await expect(a1.locator("summary")).toContainText("failed: customers.content_hash, customers.row_count")
  await expect(a2.locator("summary")).toContainText("passed all 14 checks")
  expect(await a1.evaluate((d) => (d as HTMLDetailsElement).open)).toBe(false)
  expect(await a2.evaluate((d) => (d as HTMLDetailsElement).open)).toBe(true)
  // Run-level events sit outside the groups.
  await expect(page.getByTestId("timeline").locator("> ol").first()).toContainText("Run created")
  await expect(page.getByTestId("timeline").locator("> ol").last()).toContainText("Waiting for approval")
})

test("the transform opens on the table whose checks failed", async ({ page }) => {
  await login(page, "vera")
  await openRun(page, seeds().failed)
  await expect(page.getByTestId("transform-sql")).toHaveAttribute("data-table", "orders")
  await page.getByRole("radio", { name: /Diff vs attempt 1/ }).click()
  await expect(page.getByTestId("transform-diff")).toContainText("round(trim(amount)::numeric)")
})
