import { expect, test } from "@playwright/test"

// The first-run setup screen (no user exists yet). The e2e server already has users, so the server's
// answers are stubbed here; tests/test_api_setup.py covers the real API.

test("a new install shows the setup screen instead of sign-in, and checks the passwords match", async ({ page }) => {
  let posted: unknown = null
  await page.route("**/api/setup", async (route) => {
    if (route.request().method() === "GET") return route.fulfill({ json: { needed: true } })
    posted = route.request().postDataJSON()
    return route.fulfill({ status: 403, json: { detail: "that isn't the setup code amigo serve printed" } })
  })
  await page.goto("/login")
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toHaveCount(0) // "Create admin and sign in" also matches without exact
  await page.getByLabel("Setup code").fill("abcd-efgh-jkmn")
  await page.getByLabel("Username").fill("ana")
  await page.getByLabel("Password", { exact: true }).fill("correct horse battery")
  await page.getByLabel("Password again").fill("correct horse battery!")
  await page.getByRole("button", { name: "Create admin and sign in" }).click()
  await expect(page.getByRole("alert")).toHaveText("The two passwords don't match.")
  expect(posted).toBeNull()

  await page.getByLabel("Password again").fill("correct horse battery")
  await page.getByRole("button", { name: "Create admin and sign in" }).click()
  await expect(page.getByRole("alert")).toContainText("setup code")
  expect(posted).toEqual({ code: "abcd-efgh-jkmn", username: "ana", password: "correct horse battery" })
})

test("an install with users shows sign-in", async ({ page }) => {
  await page.goto("/login")
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible()
  await expect(page.getByLabel("Setup code")).toHaveCount(0)
})

test("signed out, the front page introduces Amigo and leads to sign-in or, on a new install, setup", async ({ page }) => {
  await page.goto("/")
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Let AI write the migration")
  await expect(page.getByRole("link", { name: "Read the docs" })).toHaveAttribute("href", /getting-started/)
  await expect(page.getByTestId("works-with")).toContainText(/Reads from\s*PostgreSQL\s*MongoDB/)
  // The section links scroll the page and stay on it.
  await page.getByRole("navigation", { name: "Site" }).getByRole("link", { name: "Why" }).click()
  await expect(page.getByRole("heading", { name: "Why Amigo" })).toBeInViewport()
  await expect(page).toHaveURL(/\/$/)
  await page.getByRole("link", { name: "Sign in" }).first().click()
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeVisible()

  await page.route("**/api/setup", (r) => r.fulfill({ json: { needed: true } }))
  await page.goto("/")
  await page.getByRole("link", { name: "Set up Amigo" }).first().click()
  await expect(page.getByLabel("Setup code")).toBeVisible()
  await page.getByRole("link", { name: "Back to the home page" }).click()
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Let AI write the migration")
})

test("signed out, any other page still goes to sign-in", async ({ page }) => {
  await page.goto("/audit")
  await expect(page).toHaveURL(/\/login$/)
})
