import { expect, test } from "@playwright/test"
import { login } from "./helpers"

// Verify mode in the UI (issue #1): start from the form, watch the chunks, read the result.

test("a verification of a schema that doesn't exist ends with a plain error", async ({ page }) => {
  await login(page, "oscar")
  await page.goto("/verify")
  await page.getByLabel("Database").selectOption("staging")
  await page.getByLabel("Schema").fill("no_such_schema")
  await page.getByRole("button", { name: "Verify" }).click()
  await expect(page).toHaveURL(/\/verify\/ver-/)
  await expect(page.getByTestId("verify-badge")).toHaveText("Couldn't run", { timeout: 30_000 })
  await expect(page.getByTestId("verify-error")).toContainText("no table no_such_schema.")
})

test("a verification of staging draws every chunk and lists the checks", async ({ page }) => {
  await login(page, "oscar")
  await page.goto("/verify")
  await page.getByLabel("Database").selectOption("staging")
  await page.getByLabel("Schema").fill("app_next")
  await page.getByLabel("Quarantine table (optional)").fill("amigo_meta.rejected_rows")
  await page.getByRole("button", { name: "Verify" }).click()
  await expect(page.getByTestId("verify-badge")).toHaveText(/Passed|Failed checks/, { timeout: 60_000 })
  await expect(page.getByTestId("chunk-grid-customers")).toBeVisible()
  await expect(page.getByTestId("chunk-grid-orders")).toBeVisible()
  await expect(page.getByTestId("verify-checks").locator("li")).not.toHaveCount(0)
  // The list page shows it too, for a viewer.
  await login(page, "vera")
  await page.goto("/verify")
  await expect(page.getByTestId("verifications-table")).toContainText("staging.app_next")
  await expect(page.getByRole("button", { name: "Verify" })).toBeDisabled()
})
