import { mkdirSync } from "node:fs"
import { expect, test } from "@playwright/test"
import { authFile, seeds } from "./helpers"
import { readFileSync } from "node:fs"

const OUT = new URL("./screenshots/", import.meta.url).pathname

// The M5 gate: a full run started, watched live, inspected, approved and rolled
// back from the browser, against the real API and engine (stub model server).
test("M5 gate: start, watch, inspect, approve and roll back from the browser", async ({ browser }) => {
  test.setTimeout(180_000)
  mkdirSync(OUT, { recursive: true })
  const asUser = async (user: string) => {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, storageState: JSON.parse(readFileSync(authFile(user), "utf8")) })
    return ctx.newPage()
  }

  // The seeded run still holds the target: an approver rejects it first (which frees app_next).
  const april = await asUser("april")
  await april.goto(`/runs/${seeds().awaiting}`)
  await april.getByRole("button", { name: /Reject/ }).click()
  await april.getByLabel("Reason").fill("Superseded by a new run")
  await april.getByRole("button", { name: "Reject this run" }).click()
  await expect(april.getByTestId("state-badge")).toContainText("Rejected")

  // An operator starts a run from the browser.
  const oscar = await asUser("oscar")
  await oscar.goto("/")
  await oscar.getByRole("button", { name: "New run" }).click()
  await oscar.getByLabel("Model endpoint").selectOption("stub")
  await oscar.getByTestId("sabotage").getByRole("checkbox").check() // attempt 1 submits planted bug 1
  await oscar.getByRole("button", { name: "Start run" }).click()
  await expect(oscar).toHaveURL(/\/runs\/mig-/)
  const runId = oscar.url().split("/").pop()!

  // Watched live: the stream is live, chunks move, and the first attempt's failure shows up.
  await expect(oscar.getByTestId("stream-status")).toHaveAttribute("data-status", "live")
  await expect(oscar.getByTestId("sabotage-badge")).toBeVisible()
  await expect(oscar.getByTestId("attempt-1").locator("summary")).toContainText("failed: customers", { timeout: 60_000 })
  await expect(oscar.getByTestId("state-badge")).toContainText("Awaiting approval", { timeout: 120_000 })
  const load = (await (await oscar.request.get(`/api/runs/${runId}/chunks`)).json()).find((r: { mode: string }) => r.mode === "full")
  const total = load.chunks.length.toLocaleString("en-US") // 111 at full size
  await expect(oscar.getByTestId("chunk-summary")).toHaveText(`${total} done of ${total}`)
  await oscar.screenshot({ path: `${OUT}gate-awaiting.png` })

  // Inspected: the first sample's failed chunk, with its sample rows.
  await oscar.getByRole("tab", { name: "Sample 1" }).click()
  await oscar.getByTestId("chunk-grid-customers").focus()
  await oscar.keyboard.press("f")
  await oscar.keyboard.press("Enter")
  await expect(oscar.getByTestId("chunk-dialog")).toContainText("customers.row_count")
  await expect(oscar.getByTestId("chunk-dialog").getByTestId("sensitive-value").first()).toBeVisible()
  await oscar.getByTestId("chunk-dialog").getByRole("button", { name: "Close" }).click()
  await expect(oscar.getByTestId("chunk-dialog")).toBeHidden()
  await expect(oscar.getByTestId("approval-panel").getByRole("button", { name: /Approve/ })).toBeDisabled() // operators can't

  // Approved by an approver: the cutover happens.
  await april.goto(`/runs/${runId}`)
  await april.getByRole("button", { name: /Approve cutover/ }).click()
  await april.getByLabel(/Type the run ID/).fill(runId)
  await april.getByRole("button", { name: "Approve the cutover" }).click()
  await expect(april.getByTestId("state-badge")).toContainText("Done", { timeout: 30_000 })
  const api = await april.request.get(`/api/runs/${runId}`)
  expect((await api.json()).state).toBe("DONE")
  await april.screenshot({ path: `${OUT}gate-done.png` })

  // Rolled back.
  await april.getByRole("button", { name: /Roll back/ }).click()
  await april.getByLabel(/Type the run ID/).fill(runId)
  await april.getByRole("button", { name: "Roll back the cutover" }).click()
  await expect(april.getByTestId("state-badge")).toContainText("Rolled back", { timeout: 30_000 })
  expect((await (await april.request.get(`/api/runs/${runId}`)).json()).state).toBe("ROLLED_BACK")
  await expect(april.getByTestId("pipeline").locator('[data-status="rolled_back"]')).toBeVisible()

  // And it's all in the audit log, with users and roles.
  await april.goto(`/audit`)
  await april.getByLabel("Run").fill(runId)
  const rows = april.getByTestId("audit-table").locator("tbody tr")
  await expect(rows.first()).toBeVisible()
  const entries = await rows.evaluateAll((trs) => trs.map((tr) => [...tr.querySelectorAll("td")].slice(1, 4).map((td) => td.textContent!.trim()).join(" ")))
  expect(entries.sort()).toEqual(["april approver approved", "april approver rolled_back", "oscar operator run_started"])
})
