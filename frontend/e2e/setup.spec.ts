import { expect, test } from "@playwright/test"
import { login } from "./helpers"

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
    { id: "tables", title: "Describe the tables to migrate", done: true, detail: { config: "demo", tables: 2, error: null, source_kind: "postgres" } },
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
