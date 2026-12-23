import { expect, test, type BrowserContext, type Page } from "@playwright/test"
import { Server, apiLogin } from "./server"

// (c) Milestone 5's gate, with no TOML editing: a project fresh from `amigo init`, its databases connected
// on Setup, a goal written, a contract drafted, one rule edited, approved by a second person, a dry run,
// a full run, the cutover approved, and the result verified by the checker alone.
const server = new Server("fresh")
test.beforeAll(async () => { await server.start() })
test.afterAll(() => server.kill())

async function signIn(context: BrowserContext, user: string) {
  const { cookie } = await apiLogin(user)
  const [name, value] = cookie.split("=")
  await context.clearCookies()
  await context.addCookies([{ name, value, domain: "127.0.0.1", path: "/api", httpOnly: true, sameSite: "Strict" }])
}

const SLOTS: Record<string, string[]> = { source: ["source"], staging: ["staging", "staging_read"], target: ["target_write", "target_read"] }

async function connect(page: Page, db: string) {
  const logins = server.logins()
  const card = page.getByTestId(`db-${db}`)
  const open = card.getByRole("button", { name: "Connect" })
  if (await open.isVisible()) await open.click()
  const first = logins[SLOTS[db][0]]
  await card.getByLabel("Host").fill(first.host)
  await card.getByLabel("Port").fill(String(first.port))
  await card.getByLabel("Database").fill(first.dbname)
  for (const slot of SLOTS[db]) {
    const login = card.getByTestId(`login-${slot}`)
    await login.getByLabel("User").fill(logins[slot].user)
    await login.getByLabel("Password").fill(logins[slot].password)
  }
  await card.getByRole("button", { name: "Save and test" }).click()
  await expect(card).not.toContainText("Not connected yet", { timeout: 20_000 })
  await page.waitForTimeout(600)
}

test("c-goal-to-cutover", async ({ page, context }) => {
  test.setTimeout(420_000)

  // An admin connects the three databases and checks the model.
  await signIn(context, "ada")
  await page.goto("/setup?step=connections")
  for (const db of ["source", "staging", "target"]) await connect(page, db)
  await page.goto("/setup?step=model")
  const stub = page.getByTestId("endpoint-stub")
  await stub.getByRole("button", { name: "Test" }).click()
  await expect(stub.getByRole("status")).toContainText("answered", { timeout: 20_000 })
  await page.waitForTimeout(800)

  // An operator writes the goal; the model drafts the contract.
  await signIn(context, "oscar")
  await page.goto("/setup?step=describe")
  await page.getByLabel("What should the migration do?").pressSequentially(
    "Move customers and orders from legacy into app. Amounts become integer cents; orders without a customer go to quarantine.",
    { delay: 8 })
  await page.getByLabel("Model endpoint").selectOption("stub-drafter")
  await page.getByRole("button", { name: "Draft the contract" }).click()
  await expect(page).toHaveURL(/\/contracts\/migration$/, { timeout: 60_000 })
  await page.waitForTimeout(1500)

  // The operator edits one rule, answers the open question, and saves.
  await page.getByRole("button", { name: "Edit Quarantine: orphan customer id" }).click()
  await page.getByLabel("Quarantine when (SQL over the source alias s)")
    .fill("NOT EXISTS (SELECT 1 FROM legacy.customers c WHERE c.id = s.customer_id)")
  await page.getByRole("button", { name: "Save this item" }).click()
  await page.getByLabel(/^1\. /).pressSequentially("Yes: orders with no customer id are orphans too.", { delay: 8 })
  await page.getByRole("button", { name: "Save", exact: true }).click()
  await expect(page.getByText("Saved the draft")).toBeVisible()
  await page.waitForTimeout(1000)

  // A second person, an approver, accepts each item and approves.
  await signIn(context, "april")
  await page.goto("/contracts/migration")
  await expect(page.getByTestId("item-tables.orders.quarantine")).toContainText("NOT EXISTS")
  for (const table of ["customers", "orders"]) {
    await page.getByTestId(`review-table-${table}`).getByRole("button", { name: "Accept table", exact: true }).click()
    await page.waitForTimeout(400)
  }
  for (const inv of ["drafted_cents_total", "drafted_orders_have_customers"]) {
    const accept = page.getByRole("button", { name: `Accept ${inv}` })
    if (await accept.isVisible()) await accept.click()
  }
  // `amigo init`'s example table (never approved) isn't in the draft: the approver lets it go, tag and all.
  await page.getByTestId("review-table-accounts").getByRole("button", { name: "Remove table" }).click()
  const example = page.getByRole("button", { name: "Remove accounts_email_null_count" })
  if (await example.isVisible()) await example.click()
  await expect(page.getByTestId("review-progress")).toContainText(/\b(\d+) of \1 items decided/)
  await page.getByRole("button", { name: "Approve" }).click()
  const dialog = page.getByTestId("approve-contract-dialog")
  await dialog.getByLabel(/Type the contract name/).pressSequentially("migration", { delay: 30 })
  await dialog.getByRole("button", { name: "Approve the contract" }).click()
  await expect(page.getByText(/Approved by april/).first()).toBeVisible()
  await page.waitForTimeout(1200)

  // The operator runs a dry run, then the full run.
  await signIn(context, "oscar")
  for (const dry of [true, false]) {
    await page.goto(dry ? "/runs/new?dry=1" : "/runs/new")
    await page.getByLabel("Checker config").selectOption("migration")
    await page.getByLabel("Model endpoint").selectOption("stub")
    await page.getByRole("button", { name: dry ? "Start dry run" : "Start run" }).click()
    await expect(page).toHaveURL(/\/runs\/mig-/)
    await expect(page.getByTestId("state-badge")).toContainText(dry ? "Dry run passed" : "Awaiting approval", { timeout: 150_000 })
    await page.waitForTimeout(1500)
  }
  const runId = page.url().split("/").pop()!

  // The approver cuts over.
  await signIn(context, "april")
  await page.goto(`/runs/${runId}`)
  await page.getByRole("button", { name: /Approve cutover/ }).click()
  await page.getByLabel(/Type the run ID/).pressSequentially(runId, { delay: 20 })
  await page.getByRole("button", { name: "Approve the cutover" }).click()
  await expect(page.getByTestId("state-badge")).toContainText("Done", { timeout: 30_000 })
  await page.waitForTimeout(1500)

  // The checker alone re-reads the source and the live schema, with the run's quarantined rows.
  await signIn(context, "oscar")
  await page.goto("/verify")
  await page.getByLabel("Checker config").selectOption("migration")
  await page.getByLabel("Quarantine table (optional)").fill("amigo_meta.rejected_rows")
  await page.getByLabel("Run id (optional)").fill(runId)
  await page.getByRole("button", { name: "Verify" }).click()
  await expect(page).toHaveURL(/\/verify\/.+/)
  await expect(page.getByTestId("verify-badge")).toHaveText("Passed", { timeout: 120_000 })
  await expect(page.getByText(/^(\d+) of \1 passed$/)).toBeVisible()
  await page.waitForTimeout(2500)
})
