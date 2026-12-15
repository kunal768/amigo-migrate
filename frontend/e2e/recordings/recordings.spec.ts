import { expect, test, type BrowserContext } from "@playwright/test"
import { PORT, Server, apiLogin } from "./server"

const server = new Server()
test.beforeAll(async () => { await server.start() })
test.afterAll(() => server.kill())

async function signIn(context: BrowserContext, user: string) {
  const { cookie } = await apiLogin(user)
  const [name, value] = cookie.split("=")
  await context.addCookies([{ name, value, domain: "127.0.0.1", path: "/api", httpOnly: true, sameSite: "Strict" }])
}

// (a) The checker catches the sabotage bug, the agent retries, an approver cuts over.
test("a-sabotage-caught-retry-approve", async ({ page, context }) => {
  await signIn(context, "april")
  const oscar = await apiLogin("oscar")
  const { id } = await oscar.post("/runs", { config: "demo", endpoint: "stub", sabotage: true })
  await page.goto(`/runs/${id}`)
  await expect(page.getByTestId("attempt-1").locator("summary")).toContainText("failed: customers", { timeout: 60_000 })
  await page.getByTestId("attempt-1").locator("summary").click() // open attempt 1 to show what failed
  await expect(page.getByTestId("state-badge")).toContainText("Awaiting approval", { timeout: 90_000 })
  await page.waitForTimeout(1200)
  await page.getByRole("button", { name: /Approve cutover/ }).click()
  await page.getByLabel(/Type the run ID/).pressSequentially(id, { delay: 25 })
  await page.getByRole("button", { name: "Approve the cutover" }).click()
  await expect(page.getByTestId("state-badge")).toContainText("Done", { timeout: 30_000 })
  await page.waitForTimeout(2000)
})

// (b) A load killed mid-run (SIGKILL), the server restarted, the run resumed: the grid finishes.
test("b-killed-and-resumed", async ({ page, context }) => {
  await signIn(context, "oscar")
  const oscar = await apiLogin("oscar")
  // The previous recording cut over; roll it back so the target is free for a new load.
  const runs = await (await fetch(`http://127.0.0.1:${PORT}/api/runs`, { headers: { cookie: oscar.cookie } })).json()
  const approver = await apiLogin("april")
  for (const r of runs.filter((x: { state: string }) => x.state === "DONE")) await approver.post(`/runs/${r.id}/rollback`, { confirm: r.id })

  // Two workers instead of four, so the full load lasts long enough to be interrupted on camera.
  const { id } = await oscar.post("/runs", { config: "demo", endpoint: "stub", workers: 2 })
  await page.goto(`/runs/${id}`)
  // Kill once the full load is about 40% through, judged from the ledger (the screen lags slightly).
  await expect.poll(async () => {
    const res = await fetch(`http://127.0.0.1:${PORT}/api/runs/${id}/chunks`, { headers: { cookie: oscar.cookie } })
    const full = (await res.json()).find((r: { mode: string }) => r.mode === "full")
    return full ? full.chunks.filter((c: { status: string }) => c.status === "done").length : 0
  }, { timeout: 60_000, intervals: [100] }).toBeGreaterThan(40)
  server.kill()
  await expect(page.getByTestId("stream-status")).toHaveAttribute("data-status", "reconnecting", { timeout: 10_000 })
  await page.waitForTimeout(1500)
  await server.start()
  await expect(page.getByTestId("interrupted")).toBeVisible({ timeout: 20_000 })
  await page.waitForTimeout(800)
  await page.getByTestId("interrupted").getByRole("button", { name: "Resume" }).click()
  const { chunks } = server.expected()
  const total = (chunks.customers + chunks.orders).toLocaleString("en-US") // 111 at full size
  await expect(page.getByTestId("chunk-summary")).toHaveText(`${total} done of ${total}`, { timeout: 60_000 })
  await page.waitForTimeout(2500)
})
