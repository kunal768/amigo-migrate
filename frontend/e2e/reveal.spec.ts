import { expect, test } from "@playwright/test"
import { login, openRun, seeds } from "./helpers"

// Revealing tagged values (issue #11): off for everyone until an admin allows a role, then one sample
// row at a time, each reveal in the audit log. The seeded "awaiting" run's first sample dropped customers
// with no email, so its failed customers chunk has samples with tagged columns.

async function openFailedCustomersChunk(page: import("@playwright/test").Page) {
  await openRun(page, seeds().awaiting)
  await page.getByRole("tab", { name: "Sample 1" }).click()
  await page.getByTestId("chunk-grid-customers").focus()
  await page.keyboard.press("f")
  await page.keyboard.press("Enter")
  const dialog = page.getByTestId("chunk-dialog")
  await expect(dialog).toContainText("customers.row_count")
  return dialog
}

test("an approver can reveal one sample row once an admin allows it, and it is audited", async ({ page }) => {
  await login(page, "april")
  let dialog = await openFailedCustomersChunk(page)
  await expect(dialog.getByTestId("sensitive-value").first()).toBeVisible()
  await expect(dialog.getByTestId("reveal-sample")).toHaveCount(0) // nobody can by default

  await login(page, "ada")
  await page.goto("/admin/settings")
  const toggle = page.getByRole("switch", { name: "approver can reveal tagged values" })
  await expect(toggle).toHaveAttribute("aria-checked", "false")
  await toggle.click()
  await expect(toggle).toHaveAttribute("aria-checked", "true")

  try {
    await login(page, "april")
    dialog = await openFailedCustomersChunk(page)
    await dialog.getByTestId("reveal-sample").first().click()
    await expect(dialog.getByTestId("revealed-value").first()).toBeVisible()
    await expect(dialog).toContainText("recorded in the audit log")

    await page.goto("/audit")
    const row = page.getByTestId("audit-table").locator("tbody tr").filter({ hasText: "revealed" }).first()
    await expect(row).toContainText("april")
    await expect(row).toContainText("customers")
  } finally {
    await login(page, "ada")
    await page.goto("/admin/settings")
    await page.getByRole("switch", { name: "approver can reveal tagged values" }).click()
    await expect(page.getByRole("switch", { name: "approver can reveal tagged values" })).toHaveAttribute("aria-checked", "false")
  }
})
