import { expect, test } from "@playwright/test"
import { login, seeds } from "./helpers"

// Model evaluation results in the UI (issue #5). The evaluation is seeded by scripts/e2e_server.py:
// tasks write and repair-timezone, two runs each; three pass, one fails every attempt.

test("the evaluation list and detail show pass rates, attempts and each run", async ({ page }) => {
  await login(page, "vera")
  await page.goto("/")
  await page.getByRole("link", { name: "Evals" }).click()
  const table = page.getByTestId("evaluations-table")
  await expect(table).toContainText("gateway-external")
  await expect(table).toContainText("3 of 4 (75%)")

  await table.getByRole("link", { name: "gateway-external" }).click()
  await expect(page).toHaveURL(new RegExp(`/evals/${seeds().evaluation}$`))
  await expect(page.getByTestId("eval-badge")).toHaveText("Finished")
  await expect(page.getByTestId("eval-pass-rate")).toHaveText("3 of 4 (75%)")
  const rows = page.getByTestId("eval-tasks-table").locator("tbody tr")
  await expect(rows.nth(0)).toContainText("write")
  await expect(rows.nth(0)).toContainText("2 of 2 (100%)")
  await expect(rows.nth(1)).toContainText("repair-timezone")
  await expect(rows.nth(1)).toContainText("1 of 2 (50%)")

  // Each run links to its run page; the failed one lists the checks that failed on each attempt.
  const failed = rows.nth(1).getByRole("link", { name: /^Run 2: failed after 3 attempts/ })
  await expect(failed).toHaveAttribute("aria-label", /customers\.content_hash/)
  await failed.click()
  await expect(page).toHaveURL(/\/runs\/mig-/)
})
