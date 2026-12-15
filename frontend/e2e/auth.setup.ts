import { expect, test as setup } from "@playwright/test"
import { USERS, authFile, seeds } from "./helpers"

// One real login per user through the login form; tests reuse the session cookie.
for (const user of USERS) {
  setup(`log in as ${user}`, async ({ page }) => {
    await page.goto("/login")
    await page.getByLabel("Username").fill(user)
    await page.getByLabel("Password").fill(seeds().password)
    await page.getByRole("button", { name: "Sign in" }).click()
    await expect(page.getByRole("link", { name: "Runs" })).toBeVisible()
    await page.context().storageState({ path: authFile(user) })
  })
}
