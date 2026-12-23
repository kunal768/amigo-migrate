import { execFileSync } from "node:child_process"
import { expect, test, type Page } from "@playwright/test"
import { login } from "./helpers"

// Milestone 6: the milestone 5 flow again, into a target with no tables. The contract is drafted and
// approved; then its target DDL is drafted (the stub answers with tests/fixtures/ddl_demo.json), reviewed
// and approved on its own; a dry run and a full run use both; the cutover makes the first live schema.
// It empties the development target, so it runs last (its own project), and puts the target back after.

const REPO = new URL("../../", import.meta.url).pathname
const target = (what: "empty" | "reset") =>
  execFileSync("uv", ["run", "python", "scripts/e2e_target.py", what], { cwd: REPO, stdio: "pipe" })

async function flowShot(page: Page, name: string) {
  await page.evaluate(() => window.scrollTo(0, 0))
  await page.screenshot({ path: new URL(`./screenshots/flow/${name}.png`, import.meta.url).pathname, fullPage: true })
}

async function as(page: Page, user: string, path: string) {
  await page.context().clearCookies()
  await login(page, user)
  await page.goto(path)
}

async function acceptEverything(page: Page) {
  for (const table of ["customers", "orders"]) {
    await page.getByTestId(`review-table-${table}`).getByRole("button", { name: "Accept table", exact: true }).click()
  }
  for (const inv of ["drafted_cents_total", "drafted_orders_have_customers"]) {
    const accept = page.getByRole("button", { name: `Accept ${inv}` })
    if (await accept.isVisible()) await accept.click()
  }
}

test.beforeAll(() => { target("empty") })
test.afterAll(() => { target("reset") })

test("into an empty target: contract, then its DDL, each approved, then a dry run, a run and the first cutover", async ({ page }) => {
  test.setTimeout(300_000)

  // The operator drafts the contract: the target has no tables, so it names ddl/first/, drafted later.
  await as(page, "oscar", "/contracts")
  await page.getByLabel("What should the migration do?").fill(
    "Move customers and orders from legacy into a new app schema. Amounts become integer cents; orders without a customer go to quarantine.")
  await page.getByLabel("Contract name").fill("first")
  await page.getByLabel("Model endpoint").selectOption("stub-drafter")
  await page.getByRole("button", { name: "Draft the contract" }).click()
  await expect(page).toHaveURL(/\/contracts\/first$/, { timeout: 60_000 })
  await expect(page.getByTestId("review-progress")).toContainText("0 of")
  await acceptEverything(page)
  await page.getByLabel(/^1\. /).fill("Yes: orders with no customer id go to quarantine too.")
  await page.getByRole("button", { name: "Save" }).click()
  await expect(page.getByText("Saved the draft")).toBeVisible()

  // The approver approves the contract. The DDL is still to be drafted, so runs can't use it yet.
  await as(page, "april", "/contracts/first")
  await acceptEverything(page)
  await page.getByRole("button", { name: "Approve" }).click()
  const dialog = page.getByTestId("approve-contract-dialog")
  await dialog.getByLabel(/Type the contract name/).fill("first")
  await dialog.getByRole("button", { name: "Approve the contract" }).click()
  await expect(page).toHaveURL(/\/contracts$/)
  await expect(page.getByTestId("ddl-first")).toContainText("the DDL is still to be drafted")
  await expect(page.getByTestId("ddl-first").getByLabel("Model endpoint")).not.toHaveValue("")
  await expect(page.getByTestId("ddl-first").getByRole("button", { name: "Draft the DDL" })).toBeDisabled() // approvers don't draft
  await flowShot(page, "ddl-1-contract-approved")

  // The operator drafts the DDL from the approved contract.
  await as(page, "oscar", "/contracts")
  const item = page.getByTestId("ddl-first")
  await item.getByLabel("Anything the tables should follow (optional)").fill("Money as bigint cents.")
  await item.getByLabel("Model endpoint").selectOption("stub-ddl")
  await item.getByRole("button", { name: "Draft the DDL" }).click()
  await expect(page).toHaveURL(/\/contracts\/first\/ddl$/, { timeout: 60_000 })
  await expect(page.getByTestId("ddl-tables")).toContainText("customers")
  await expect(page.getByTestId("ddl-tables")).toContainText("orders")
  await expect(page.getByRole("button", { name: "Approve" })).toBeDisabled() // asked for it: can't approve it
  await flowShot(page, "ddl-2-drafted")

  // An edit that breaks the DDL is refused with the reason; the saved draft stays as it was.
  const schema = page.getByRole("textbox", { name: "schema.sql" })
  const drafted = await schema.inputValue()
  await schema.fill(`${drafted}\nDROP TABLE customers;\n`)
  await page.getByRole("button", { name: "Save" }).click()
  await expect(page.getByTestId("ddl-errors")).toContainText("DROP")
  await flowShot(page, "ddl-3-edit-refused")
  await schema.fill(drafted)

  // The approver approves the DDL.
  await as(page, "april", "/contracts/first/ddl")
  await expect(page.getByRole("textbox", { name: "schema.sql" })).toHaveValue(drafted)
  await page.getByRole("button", { name: "Approve" }).click()
  const ddlDialog = page.getByTestId("approve-ddl-dialog")
  await ddlDialog.getByLabel(/Type the contract name/).fill("first")
  await flowShot(page, "ddl-4-approve-dialog")
  await ddlDialog.getByRole("button", { name: "Approve the DDL" }).click()
  await expect(page).toHaveURL(/\/contracts$/)
  await expect(page.getByTestId("ddl-first")).toHaveCount(0)
  await expect(page.getByText(/target DDL approved by april/)).toBeVisible()
  await flowShot(page, "ddl-5-approved")

  // A dry run, then a run, on both approvals.
  await as(page, "oscar", "/runs/new?dry=1")
  await page.getByLabel("Checker config").selectOption("first")
  await expect(page.getByLabel("Task description")).toHaveValue("first")
  await page.getByLabel("Model endpoint").selectOption("stub")
  await page.getByRole("button", { name: "Start dry run" }).click()
  await expect(page).toHaveURL(/\/runs\/mig-/)
  await expect(page.getByTestId("state-badge")).toContainText("Dry run passed", { timeout: 120_000 })
  await flowShot(page, "ddl-6-dry-run-passed")

  await page.goto("/runs/new")
  await page.getByLabel("Checker config").selectOption("first")
  await page.getByLabel("Model endpoint").selectOption("stub")
  await page.getByRole("button", { name: "Start run" }).click()
  await expect(page).toHaveURL(/\/runs\/mig-/)
  const runId = page.url().split("/").pop()!
  await expect(page.getByTestId("state-badge")).toContainText("Awaiting approval", { timeout: 120_000 })

  // The first cutover: there was no live schema, so there is nothing to roll back to.
  await as(page, "april", `/runs/${runId}`)
  await page.getByRole("button", { name: /Approve cutover/ }).click()
  await page.getByLabel(/Type the run ID/).fill(runId)
  await page.getByRole("button", { name: "Approve the cutover" }).click()
  await expect(page.getByTestId("state-badge")).toContainText("Done", { timeout: 30_000 })
  expect((await (await page.request.get(`/api/runs/${runId}`)).json()).state).toBe("DONE")
  await page.screenshot({ path: new URL("./screenshots/flow/ddl-7-first-cutover-done.png", import.meta.url).pathname })
  await page.getByRole("button", { name: /Roll back/ }).click()
  await page.getByLabel(/Type the run ID/).fill(runId)
  await page.getByRole("button", { name: "Roll back the cutover" }).click()
  await expect(page.getByText(/app_prev does not exist, so there is nothing to swap back/)).toBeVisible()
  expect((await (await page.request.get(`/api/runs/${runId}`)).json()).state).toBe("DONE")
})
