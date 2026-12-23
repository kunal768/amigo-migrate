import { expect, test, type Page } from "@playwright/test"
import { login } from "./helpers"

// Milestone 5: from a goal to an approved contract to a dry run, with no TOML editing. The stub drafter
// answers with tests/fixtures/draft_demo.json; the stub transform model with the correct demo SQL.

// From the top: a full-page shot of a scrolled page draws the sticky top bar over whatever is at the
// scroll position (the Review screen's Discard, Save and Approve buttons, for one).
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

test("a goal becomes a draft, an operator edits a rule, an approver approves it, and a dry run uses it", async ({ page }) => {
  test.setTimeout(180_000)
  await as(page, "oscar", "/contracts")
  await page.getByLabel("What should the migration do?").fill(
    "Move customers and orders from legacy into app. Amounts become integer cents; orders without a customer go to quarantine.")
  await page.getByLabel("Contract name").fill("shop")
  await page.getByLabel("Model endpoint").selectOption("stub-drafter")
  await page.getByRole("button", { name: "Draft the contract" }).click()
  await expect(page).toHaveURL(/\/contracts\/shop$/, { timeout: 60_000 })
  const progress = page.getByTestId("review-progress")
  await expect(progress).toContainText("0 of")
  await expect(page.getByText("A new contract: every item is new.")).toBeVisible()
  await flowShot(page, "contract-1-drafted")

  // The operator edits one rule, answers the question, and saves; approving isn't theirs.
  await page.getByRole("button", { name: "Edit Quarantine: orphan customer id" }).click()
  const condition = page.getByLabel("Quarantine when (SQL over the source alias s)")
  await condition.fill("NOT EXISTS (SELECT 1 FROM legacy.customers c WHERE c.id = s.customer_id)")
  await page.getByRole("button", { name: "Save this item" }).click()
  await expect(page.getByTestId("item-tables.orders.quarantine")).toContainText("accepted")
  await acceptEverything(page)
  await page.getByLabel(/^1\. /).fill("Yes: orders with no customer id are orphans too, and go to quarantine.")
  await expect(progress).toContainText("1 of 1 questions answered")
  await flowShot(page, "contract-2-edited-by-the-operator")
  await page.getByRole("button", { name: "Save" }).click()
  await expect(page.getByText("Saved the draft")).toBeVisible()
  await expect(page.getByRole("button", { name: "Approve" })).toBeDisabled()

  // The approver reviews it: the edit and the answer were saved; each item is accepted again by the approver.
  await as(page, "april", "/contracts/shop")
  await expect(page.getByTestId("item-tables.orders.quarantine")).toContainText("NOT EXISTS (SELECT 1 FROM legacy.customers c WHERE c.id = s.customer_id)")
  await expect(page.getByLabel(/^1\. /)).toHaveValue(/orphans too/)
  await expect(page.getByRole("button", { name: "Approve" })).toBeDisabled()
  await acceptEverything(page)
  await flowShot(page, "contract-3-ready-for-the-approver")
  await page.getByRole("button", { name: "Approve" }).click()
  const dialog = page.getByTestId("approve-contract-dialog")
  await dialog.getByLabel(/Type the contract name/).fill("shop")
  await flowShot(page, "contract-4-approve-dialog")
  await dialog.getByRole("button", { name: "Approve the contract" }).click()
  await expect(page).toHaveURL(/\/contracts$/)
  await expect(page.getByText(/Approved by april/).first()).toBeVisible()
  await flowShot(page, "contract-5-approved")

  // The operator starts a dry run on it: the approved task is picked with it.
  await as(page, "oscar", "/runs/new?dry=1")
  await page.getByLabel("Checker config").selectOption("shop")
  await expect(page.getByLabel("Task description")).toHaveValue("shop")
  await page.getByLabel("Model endpoint").selectOption("stub")
  await page.getByRole("button", { name: "Start dry run" }).click()
  await expect(page).toHaveURL(/\/runs\/mig-/)
  await expect(page.getByTestId("state-badge")).toContainText("Dry run passed", { timeout: 120_000 })
  await flowShot(page, "contract-6-dry-run-passed")
})

test("New run says why it refuses a contract that isn't approved", async ({ page }) => {
  await login(page, "oscar")
  await page.route("**/api/catalog", async (route) => {
    const res = await route.fetch()
    const body = await res.json()
    for (const c of body.configs) {
      if (c.name === "demo") c.approval = { approved: false, problem: "configs/demo.toml changed after april approved it on 2026-12-22 10:00 UTC: a person with the approver role approves it on the Review screen, or with `amigo contract approve demo`" }
    }
    await route.fulfill({ response: res, json: body })
  })
  await page.goto("/runs/new")
  await page.getByLabel("Checker config").selectOption("demo")
  await expect(page.getByRole("alert")).toContainText("configs/demo.toml changed after april approved it")
  await expect(page.getByRole("link", { name: "Review and approve contracts" })).toBeVisible()
  await expect(page.getByRole("button", { name: /Start/ })).toBeDisabled()
})

test("only an approver can remove a drafted sensitive tag", async ({ page }) => {
  await login(page, "oscar")
  await page.goto("/contracts/demo")
  const email = page.getByTestId("item-tables.customers.columns.email")
  await expect(email).toContainText("sensitive")
  await expect(email.getByRole("button", { name: "Remove email" })).toBeDisabled()
  await email.getByRole("button", { name: "Edit email" }).click()
  await expect(email.getByLabel(/Sensitive: its values never reach a model/)).toBeDisabled()
  await expect(email.getByText("only an approver can remove this tag")).toBeVisible()
})

test("the Review screen has its own tour", async ({ page }) => {
  await login(page, "april")
  await page.goto("/contracts/demo")
  await expect(page.getByTestId("review-progress")).toBeVisible()
  await page.getByRole("button", { name: "Help" }).click()
  await page.getByRole("menuitem", { name: "Take the tour" }).click()
  await expect(page.locator(".driver-popover-title")).toHaveText("Review a draft")
  await page.getByRole("button", { name: "Next" }).click()
  await expect(page.locator(".driver-popover-title")).toHaveText("What's left")
  await page.keyboard.press("Escape")
})

test("on a phone, the top bar doesn't cover Discard, Save and Approve when they are scrolled into view", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await login(page, "april")
  await page.goto("/contracts/demo")
  await expect(page.getByTestId("review-progress")).toBeVisible()
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight)) // from the bottom
  await page.getByRole("button", { name: "Approve" }).evaluate((b) => b.scrollIntoView({ block: "start" }))
  expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(0) // really scrolled, not just at the top
  for (const name of ["Discard", "Save", "Approve"]) {
    // what a tap at the button's centre hits: the button (or, for a disabled one, its tooltip wrapper), not the bar
    const hit = await page.getByRole("button", { name, exact: true }).evaluate((b) => {
      const r = b.getBoundingClientRect()
      const el = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)
      if (!el) return "nothing"
      if (el.closest("header")) return "the top bar"
      return b.contains(el) || el.contains(b) ? "the button" : el.tagName
    })
    expect(hit, name).toBe("the button")
  }
  await page.screenshot({ path: new URL("./screenshots/flow/contract-review-phone-buttons.png", import.meta.url).pathname })
})
