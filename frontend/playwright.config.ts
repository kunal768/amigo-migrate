import { defineConfig, devices } from "@playwright/test"

// The server seeds real runs (real engine, fake model) into a scratch state DB,
// then serves the API and the built UI on one origin. Build the UI first.
export default defineConfig({
  testDir: "e2e",
  // Recordings (e2e/recordings) run only through playwright.record.config.ts (make record).
  // A project-level testIgnore replaces this one, so each project lists them too.
  testIgnore: ["**/recordings/**"],
  timeout: 60_000,
  workers: 1,
  reporter: [["list"]],
  use: { baseURL: "http://127.0.0.1:8766", trace: "retain-on-failure" },
  projects: [
    { name: "setup", testMatch: /auth\.setup\.ts/ },
    { name: "chromium", use: { ...devices["Desktop Chrome"] }, dependencies: ["setup"], testIgnore: [/(auth\.setup|gate|bench|empty-target)\.(spec\.)?ts/, "**/recordings/**"] },
    // The grid benchmark is its own project and nothing depends on it, so a slow machine
    // failing its budget never skips other tests.
    { name: "bench", use: { ...devices["Desktop Chrome"] }, dependencies: ["setup"], testMatch: /bench\.spec\.ts/ },
    // The M5 gate changes state (rejects, starts, approves, rolls back), so it runs last.
    { name: "gate", use: { ...devices["Desktop Chrome"] }, dependencies: ["chromium"], testMatch: /gate\.spec\.ts/ },
    // Milestone 6 empties the development target (and puts it back after), so it runs after everything else.
    { name: "empty-target", use: { ...devices["Desktop Chrome"] }, dependencies: ["gate"], testMatch: /empty-target\.spec\.ts/ },
  ],
  webServer: {
    command: "cd .. && uv run python scripts/e2e_server.py --port 8766",
    url: "http://127.0.0.1:8766/api/me",
    timeout: 240_000,
    reuseExistingServer: false,
    stdout: "pipe",
  },
})
