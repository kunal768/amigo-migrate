import { mkdirSync, writeFileSync, readFileSync, existsSync } from "node:fs"
import AxeBuilder from "@axe-core/playwright"
import { expect, test, type Page } from "@playwright/test"
import { login, openRun, seeds, setTheme } from "./helpers"

const OUT = new URL("./screenshots/", import.meta.url).pathname
const AXE = `${OUT}axe.json`
const VIEWPORTS = { desktop: { width: 1440, height: 900 }, mobile: { width: 390, height: 844 } }

type Shot = { user: string | null; open: (page: Page) => Promise<void> }
const RUN = (key: keyof ReturnType<typeof seeds>) => async (page: Page) => { await openRun(page, seeds()[key]); await page.waitForTimeout(600) }
const PATH = (path: string, ready: (page: Page) => Promise<void>) => async (page: Page) => { await page.goto(path); await ready(page); await page.waitForLoadState("networkidle") }

const SHOTS: Record<string, Shot> = {
  home: { user: null, open: PATH("/", (p) => expect(p.getByRole("link", { name: "Sign in" }).first()).toBeVisible()) },
  login: { user: null, open: PATH("/login", (p) => expect(p.getByRole("button", { name: "Sign in" })).toBeVisible()) },
  // A new install, before its first admin: the server's answer is stubbed, since the e2e server has users.
  setup: { user: null, open: async (p) => {
    await p.route("**/api/setup", (r) => r.fulfill({ json: { needed: true } }))
    await p.goto("/login")
    await expect(p.getByRole("button", { name: "Create admin and sign in" })).toBeVisible()
    await p.waitForLoadState("networkidle")
  } },
  setup_databases: { user: "ada", open: PATH("/setup?step=connections", (p) => expect(p.getByTestId("source-kind")).toBeVisible()) },
  // MongoDB picked on the Source card, not saved yet: the database field and what switching does.
  setup_source_mongodb: { user: "ada", open: async (p) => {
    await p.goto("/setup?step=connections")
    const kind = p.getByTestId("source-kind")
    await kind.getByText("MongoDB", { exact: true }).click()
    await kind.getByLabel("Database").fill("shop")
    await expect(kind.getByRole("button", { name: "Switch to MongoDB" })).toBeVisible()
    await p.waitForLoadState("networkidle")
  } },
  runs: { user: "april", open: PATH("/", (p) => expect(p.getByText(seeds().awaiting).filter({ visible: true }).first()).toBeVisible()) },
  new_run: { user: "oscar", open: PATH("/runs/new", (p) => expect(p.getByText("What this run will check")).toBeVisible()) },
  contracts: { user: "oscar", open: PATH("/contracts", (p) => expect(p.getByTestId("ddl-demo_first")).toBeVisible()) },
  // The seeded draft of demo against the approved demo contract: changed, new, unchanged and dropped items.
  review: { user: "april", open: PATH("/contracts/demo", (p) => expect(p.getByTestId("review-progress")).toBeVisible()) },
  // The seeded DDL draft of demo_first (a contract whose target has no tables yet), asked for by oscar.
  ddl_review: { user: "april", open: PATH("/contracts/demo_first/ddl", (p) => expect(p.getByTestId("ddl-tables")).toBeVisible()) },
  review_operator: { user: "oscar", open: PATH("/contracts/demo", (p) => expect(p.getByTestId("review-progress")).toBeVisible()) },
  setup_describe: { user: "ada", open: PATH("/setup?step=describe", (p) => expect(p.getByRole("heading", { name: "Describe the migration" })).toBeVisible()) },
  setup_contract: { user: "ada", open: PATH("/setup?step=contract", (p) => expect(p.getByRole("heading", { name: "Review and approve the contract" })).toBeVisible()) },
  awaiting: { user: "april", open: RUN("awaiting") },
  awaiting_starter: { user: "solo", open: RUN("awaiting") },
  failed: { user: "april", open: RUN("failed") },
  tool_text: { user: "april", open: RUN("tool_text") },
  dry_run: { user: "april", open: RUN("dry") },
  rolled_back: { user: "april", open: RUN("rolled_back") },
  evals: { user: "vera", open: PATH("/evals", (p) => expect(p.getByTestId("evaluations-table")).toBeVisible()) },
  eval_detail: { user: "vera", open: async (p) => { await p.goto(`/evals/${seeds().evaluation}`); await expect(p.getByTestId("eval-tasks-table")).toBeVisible(); await p.waitForLoadState("networkidle") } },
  audit: { user: "vera", open: PATH("/audit", (p) => expect(p.getByTestId("audit-table")).toBeVisible()) },
  admin_users: { user: "ada", open: PATH("/admin/users", (p) => expect(p.getByTestId("users")).toBeVisible()) },
  admin_endpoints: { user: "ada", open: PATH("/admin/endpoints", (p) => expect(p.getByText("vllm-internal")).toBeVisible()) },
  admin_tags: { user: "ada", open: PATH("/admin/tags", (p) => expect(p.getByText("Sensitive").first()).toBeVisible()) },
  admin_settings: { user: "ada", open: PATH("/admin/settings", (p) => expect(p.getByText("Separation of duties")).toBeVisible()) },
}

for (const theme of ["dark", "light"] as const) {
  for (const [vp, size] of Object.entries(VIEWPORTS)) {
    for (const [name, shot] of Object.entries(SHOTS)) {
      test(`${name} · ${theme} · ${vp}`, async ({ page }) => {
        mkdirSync(`${OUT}full`, { recursive: true })
        await page.setViewportSize(size)
        await setTheme(page, theme)
        if (shot.user) await login(page, shot.user)
        await shot.open(page)
        const file = `${name}-${theme}-${vp}`
        await page.screenshot({ path: `${OUT}${file}.png` }) // what a person sees at this size
        await page.screenshot({ path: `${OUT}full/${file}.png`, fullPage: true })
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
        expect(overflow, "horizontal overflow (px)").toBeLessThanOrEqual(0)
        const axe = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze()
        const results = existsSync(AXE) ? JSON.parse(readFileSync(AXE, "utf8")) : {}
        results[file] = axe.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length, help: v.help,
                                                     targets: v.nodes.slice(0, 3).map((n) => n.target.join(" ")) }))
        writeFileSync(AXE, JSON.stringify(results, null, 2))
        expect(axe.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).slice(0, 2).join(", ")}`)).toEqual([])
      })
    }
  }
}
