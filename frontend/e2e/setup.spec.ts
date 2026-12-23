import { expect, test } from "@playwright/test"
import { login, seeds } from "./helpers"

// Screenshots of a flow, step by step, next to the per-screen set that screens.spec.ts writes.
const flowShot = (page: import("@playwright/test").Page, name: string) =>
  page.screenshot({ path: new URL(`./screenshots/flow/${name}.png`, import.meta.url).pathname, fullPage: true })

// The Setup page and the guided tour (issue #54), against the real API: the e2e server's connections are set,
// its source and staging roles are real, and the stub model server answers model tests.

test("the Setup page shows three databases, says what Amigo connects to, and Test checks read-only logins", async ({ page }) => {
  await login(page, "ada")
  await page.goto("/setup?step=connections")
  await expect(page.getByRole("heading", { name: "Connect your databases" })).toBeVisible()
  await expect(page.getByTestId("supported-sources")).toContainText("PostgreSQL or MongoDB")
  for (const db of ["source", "staging", "target"]) await expect(page.getByTestId(`db-${db}`)).toBeVisible()
  const staging = page.getByTestId("db-staging")
  await staging.getByRole("button", { name: "Test", exact: true }).click()
  await expect(staging.getByRole("status").filter({ hasText: "Checker login (read-only)" })).toContainText("The role is read-only")
  await expect(staging.getByRole("status").filter({ hasText: "Loader login (read-write)" })).toContainText("can create schemas")
  await staging.getByRole("button", { name: "Change" }).click()
  await expect(staging.getByText("the checker reads with the second, which can't write")).toBeVisible()
})

test("an admin switches the source to MongoDB and back on the Source card, then reconnects it", async ({ page }) => {
  await login(page, "ada")
  await page.goto("/setup?step=connections")
  const card = page.getByTestId("db-source")
  const kind = page.getByTestId("source-kind")
  await expect(card.getByText("PostgreSQL", { exact: true }).first()).toBeVisible()
  await kind.getByText("MongoDB", { exact: true }).click()
  await expect(kind).toContainText("clears the saved source login")
  await expect(kind.getByRole("button", { name: "Switch to MongoDB" })).toBeDisabled() // needs a database name
  await kind.getByLabel("Database").fill("shop")
  await flowShot(page, "source-switch-1-mongodb-picked")
  await kind.getByRole("button", { name: "Switch to MongoDB" }).click()
  await expect(page.getByText("The source is now MongoDB, database shop.")).toBeVisible()
  await expect(page.getByTestId("supported-sources")).toContainText("This project reads from MongoDB")
  await expect(card.getByText("MongoDB", { exact: true }).first()).toBeVisible() // the card is for the new kind
  await expect(page.getByTestId("source-kind").getByLabel("Database")).toHaveValue("shop")
  await flowShot(page, "source-switch-2-now-mongodb")
  // The demo's tables are written for PostgreSQL, so the Describe step now says what to change.
  await page.goto("/setup?step=describe")
  await expect(page.getByText("keyed on _id").first()).toBeVisible()
  await flowShot(page, "source-switch-3-tables-step-says-what-to-change")

  await page.goto("/setup?step=connections")
  await page.getByTestId("source-kind").getByText("PostgreSQL", { exact: true }).click()
  await page.getByTestId("source-kind").getByRole("button", { name: "Switch to PostgreSQL" }).click()
  await expect(page.getByText("The source is now PostgreSQL.")).toBeVisible()
  const source = page.getByTestId("db-source")
  await expect(source).toContainText("Not connected yet") // switching cleared the saved login
  await flowShot(page, "source-switch-4-back-to-postgres-login-cleared")
  const connect = source.getByRole("button", { name: "Connect" })
  if (await connect.isVisible()) await connect.click() // the form may already be open for a card with no login
  await source.getByRole("switch", { name: "Paste connection URLs instead" }).click()
  await source.getByRole("textbox", { name: "Connection URL" }).fill(seeds().source_url)
  await source.getByRole("button", { name: "Save and test" }).click()
  await expect(source.getByRole("status").filter({ hasText: "Read-only login" })).toContainText("The role is read-only")
  await flowShot(page, "source-switch-5-reconnected-and-tested")
})

test("the model step tests an endpoint and offers presets for adding one", async ({ page }) => {
  await login(page, "ada")
  await page.goto("/setup?step=model")
  const stub = page.getByTestId("endpoint-stub")
  await stub.getByRole("button", { name: "Test" }).click()
  await expect(stub.getByRole("status")).toContainText("answered")
  await page.getByRole("button", { name: "Add a model" }).click()
  const add = page.getByTestId("add-endpoint")
  await add.getByText("Claude (Anthropic API)").click()
  await expect(add.getByLabel("Base URL")).toHaveValue("https://api.anthropic.com/v1/")
  await expect(add.getByLabel("API key", { exact: true })).toBeVisible()
  await add.getByRole("button", { name: "Cancel" }).click()
})

test("someone without the admin role sees where setup stands but can't change it", async ({ page }) => {
  await login(page, "vera")
  await page.goto("/setup")
  await expect(page.getByText("Changing it needs the admin role")).toBeVisible()
  await expect(page.getByRole("button", { name: "Save and test" })).toHaveCount(0)
})

test("until setup is done, Runs shows the checklist and New run stays off", async ({ page }) => {
  await page.route("**/api/onboarding", (r) => r.fulfill({ json: { ready: false, steps: [
    { id: "connections", title: "Connect your databases", done: false, detail: { source: false, staging: true, staging_read: true, target_read: true, target_write: true } },
    { id: "model", title: "Choose a model", done: true, detail: { default_endpoint: "vllm-internal", model: "m", needs_key: false, tested: true } },
    { id: "describe", title: "Describe the migration", done: true, detail: { config: "demo", tables: 2, error: null, source_kind: "postgres", draft: false } },
    { id: "contract", title: "Review and approve the contract", done: true, detail: { config: "demo", task: "demo", draft: false, approved: true, approved_by: "april" } },
    { id: "first_run", title: "Start a dry run", done: false, detail: {} },
  ] } }))
  await login(page, "ada")
  await page.goto("/")
  const checklist = page.getByTestId("setup-checklist")
  await expect(checklist).toContainText("Still to connect: the source.")
  await expect(page.getByRole("button", { name: "New run" })).toBeDisabled()
  await checklist.getByRole("link", { name: "Continue setup" }).click()
  await expect(page).toHaveURL(/\/setup/)
})

test("the tour starts from Help and walks through the app", async ({ page }) => {
  await login(page, "oscar")
  await page.goto("/")
  await page.getByRole("button", { name: "Help" }).click()
  await page.getByRole("menuitem", { name: "Take the tour" }).click()
  await expect(page.getByText("Welcome to Amigo")).toBeVisible()
  await page.getByRole("button", { name: "Next" }).click()
  await expect(page.locator(".driver-popover-title")).not.toHaveText("Welcome to Amigo")
  await page.keyboard.press("Escape")
  await expect(page.locator(".driver-popover")).toHaveCount(0)
})

test("signed in, About Amigo shows the front page with a way back into the app", async ({ page }) => {
  await login(page, "oscar")
  await page.goto("/")
  await page.getByRole("button", { name: "Help" }).click()
  await page.getByRole("menuitem", { name: "About Amigo" }).click()
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Make it prove every row")
  await page.getByRole("link", { name: "Open Amigo" }).first().click()
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible()
})
