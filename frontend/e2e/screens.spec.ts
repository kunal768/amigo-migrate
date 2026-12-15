import { mkdirSync, writeFileSync } from "node:fs"
import AxeBuilder from "@axe-core/playwright"
import { expect, test } from "@playwright/test"
import { login, openRun, seeds, setTheme } from "./helpers"

const OUT = new URL("./screenshots/", import.meta.url).pathname
const VIEWPORTS = { desktop: { width: 1440, height: 900 }, mobile: { width: 390, height: 844 } }
const results: Record<string, unknown> = {}

for (const theme of ["dark", "light"] as const) {
  for (const [vp, size] of Object.entries(VIEWPORTS)) {
    for (const page_ of ["login", "awaiting", "awaiting_starter", "failed", "tool_text"] as const) {
      test(`${page_} · ${theme} · ${vp}`, async ({ page }) => {
        mkdirSync(`${OUT}full`, { recursive: true })
        await page.setViewportSize(size)
        await setTheme(page, theme)
        if (page_ === "login") {
          await page.goto("/login")
          await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible()
        } else {
          // awaiting_starter: the same run seen by solo, who started it (separation of duties)
          await login(page, page_ === "awaiting_starter" ? "solo" : "april")
          await openRun(page, seeds()[page_ === "awaiting_starter" ? "awaiting" : page_])
          await page.waitForTimeout(600) // Shiki highlighting and grid paint
        }
        const name = `${page_}-${theme}-${vp}`
        await page.screenshot({ path: `${OUT}${name}.png` }) // what a person sees at this size
        await page.screenshot({ path: `${OUT}full/${name}.png`, fullPage: true })
        // No horizontal scrolling at any width.
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
        expect(overflow, "horizontal overflow (px)").toBeLessThanOrEqual(0)
        const axe = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze()
        results[name] = axe.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length, help: v.help,
                                                     targets: v.nodes.slice(0, 3).map((n) => n.target.join(" ")) }))
        writeFileSync(`${OUT}axe.json`, JSON.stringify(results, null, 2))
      })
    }
  }
}
