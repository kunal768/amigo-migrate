import { readFileSync } from "node:fs"
import { expect, type Page } from "@playwright/test"

/** Chunk counts and sampled chunks, read from the source database by scripts/e2e_server.py (tests/scale.py). */
export interface Expected { chunks: { customers: number; orders: number }; sample_seqs: { customers: number[]; orders: number[] } }
export interface Seeds { rolled_back: string; tool_text: string; failed: string; dry: string; awaiting: string; evaluation: string; password: string; source_url: string; expected: Expected }
export const seeds = (): Seeds => JSON.parse(readFileSync(new URL("./.seed.json", import.meta.url), "utf8"))

export async function setTheme(page: Page, theme: "dark" | "light") {
  await page.addInitScript((t) => { try { localStorage.setItem("amigo-theme", t) } catch { /* */ } }, theme)
}

export const USERS = ["ada", "oscar", "april", "vera", "solo"] as const
export const authFile = (user: string) => new URL(`./.auth/${user}.json`, import.meta.url).pathname

/** Reuse the session saved by auth.setup.ts: Amigo rate-limits logins (10/min per user),
    so tests don't log in again and again. */
export async function login(page: Page, user: string) {
  const state = JSON.parse(readFileSync(authFile(user), "utf8"))
  await page.context().addCookies(state.cookies)
}

export async function openRun(page: Page, id: string) {
  await page.goto(`/runs/${id}`)
  await expect(page.getByTestId("state-badge")).toBeVisible()
  await expect(page.getByTestId("stream-status")).toHaveAttribute("data-status", /live|ended/)
  await page.waitForLoadState("networkidle")
}
