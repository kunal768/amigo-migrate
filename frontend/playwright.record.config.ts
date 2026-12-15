import { defineConfig, devices } from "@playwright/test"

// The two demo recordings (make record). No managed web server: recording (b)
// kills and restarts the server itself. Output: test-results/…/video.webm,
// converted by scripts/convert_recordings.sh into docs/media/.
export default defineConfig({
  testDir: "e2e/recordings",
  timeout: 180_000,
  workers: 1,
  reporter: [["list"]],
  outputDir: "test-results/recordings",
  projects: [{
    name: "recordings",
    use: {
      ...devices["Desktop Chrome"],
      viewport: { width: 1280, height: 720 },
      video: { mode: "on", size: { width: 1280, height: 720 } },
      baseURL: "http://127.0.0.1:8770",
    },
  }],
})
