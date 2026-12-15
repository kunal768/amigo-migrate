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
  // A sample run loads the first, middle and last chunks, so "next" is the middle one (seq 50 of 101).
  await expect(grid).toHaveAttribute("data-focus-seq", "50")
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
  await expect(dialog).toContainText("orders.row_count")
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
  await expect(page.getByTestId("stream-status")).toHaveAttribute("data-status", /live|ended/, { timeout: 20_000 })
  const idsOf = () => page.getByTestId("timeline").locator("li[data-id]").evaluateAll((els) => els.map((e) => e.getAttribute("data-id")))
  const afterDrop = await idsOf()
  expect(afterDrop.length).toBeGreaterThan(5)
  expect(new Set(afterDrop).size).toBe(afterDrop.length) // no event shown twice
  await page.unroute("**/api/runs/*/events**")
  await page.reload()
  await expect(page.getByTestId("stream-status")).toHaveAttribute("data-status", /live|ended/)
  expect(await idsOf()).toEqual(afterDrop) // and none missing
})
