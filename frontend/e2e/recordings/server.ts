import { spawn, type ChildProcess } from "node:child_process"
import { mkdtempSync, readFileSync } from "node:fs"
import { tmpdir } from "node:os"
import path from "node:path"

const REPO = path.resolve(import.meta.dirname, "../../..")
export const PORT = 8770
export const PASSWORD = "e2e-password-123"

/** Amigo on PORT with only the users seeded and the target reset; restartable on the same state.
 *  seed "fresh": a new `amigo init` project with no connection saved and no contract (recording c). */
export class Server {
  proc: ChildProcess | null = null
  readonly workDir = mkdtempSync(path.join(tmpdir(), "amigo-rec-"))
  constructor(readonly seed: "users" | "fresh" = "users") {}

  async start(): Promise<void> {
    this.proc = spawn("uv", ["run", "python", "scripts/e2e_server.py", "--port", String(PORT), "--seed", this.seed,
                             "--work-dir", this.workDir], { cwd: REPO, stdio: "ignore", detached: true })
    for (let i = 0; i < 300; i++) {
      try {
        if ((await fetch(`http://127.0.0.1:${PORT}/api/me`)).status === 401) return
      } catch { /* not up yet */ }
      await new Promise((r) => setTimeout(r, 200))
    }
    throw new Error("server didn't start")
  }

  /** Chunk counts read from the source by the server (scripts/e2e_server.py writes them on start). */
  expected(): { chunks: { customers: number; orders: number } } {
    return JSON.parse(readFileSync(path.join(this.workDir, "expected.json"), "utf8"))
  }

  /** The logins a person would type on Setup (written by scripts/e2e_server.py --seed fresh). */
  logins(): Record<string, { host: string; port: string; dbname: string; user: string; password: string }> {
    return JSON.parse(readFileSync(path.join(this.workDir, "connections.json"), "utf8"))
  }

  /** SIGKILL the whole process group: the API, the run worker, the engine and the stub. */
  kill(): void {
    if (this.proc?.pid) process.kill(-this.proc.pid, "SIGKILL")
    this.proc = null
  }
}

export async function apiLogin(user: string) {
  const res = await fetch(`http://127.0.0.1:${PORT}/api/auth/login`, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ username: user, password: PASSWORD }),
  })
  const cookie = res.headers.get("set-cookie")!.split(";")[0]
  return {
    cookie,
    post: (p: string, body: unknown) => fetch(`http://127.0.0.1:${PORT}/api${p}`, {
      method: "POST", headers: { "content-type": "application/json", cookie, "X-Amigo-Request": "1" }, body: JSON.stringify(body),
    }).then((r) => r.json()),
  }
}
