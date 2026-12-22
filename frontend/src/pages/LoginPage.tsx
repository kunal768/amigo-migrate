import { useState } from "react"
import { Link, useNavigate, useLocation } from "react-router"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { api, ApiError } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Logo } from "@/components/Logo"
import { ArrowLeft } from "lucide-react"

/** The sign-in page, or, while no user exists yet, the one-time setup of the first admin. */
export function LoginPage() {
  const setup = useQuery({
    queryKey: ["setup"],
    queryFn: () => api.get<{ needed: boolean }>("/setup"),
    retry: false,
    staleTime: 0,
  })
  const needed = setup.data?.needed === true
  return (
    <main className="grid min-h-dvh place-items-center px-4">
      <div className="w-full max-w-sm space-y-6">
        <div className="space-y-1">
          <Link to="/" className="flex w-fit items-center gap-2 rounded text-lg font-semibold tracking-tight outline-none focus-visible:ring-2 focus-visible:ring-ring">
            <Logo size={28} />
            Amigo
          </Link>
          <p className="text-muted-foreground">
            {needed
              ? "Welcome. Create the first admin to finish setting up."
              : "Verified data migrations. Sign in to continue."}
          </p>
        </div>
        {setup.isPending ? null : needed ? <SetupForm /> : <SignInForm />}
        <Link to="/" className="inline-flex items-center gap-1.5 text-[13px] text-muted-foreground underline-offset-2 outline-none hover:text-foreground hover:underline focus-visible:underline">
          <ArrowLeft className="size-3.5" aria-hidden /> Back to the home page
        </Link>
      </div>
    </main>
  )
}

function useFinish() {
  const nav = useNavigate()
  const loc = useLocation()
  const qc = useQueryClient()
  return async (to?: string) => {
    await qc.invalidateQueries({ queryKey: ["me"] })
    await qc.invalidateQueries({ queryKey: ["setup"] })
    nav(to ?? (loc.state as { from?: string } | null)?.from ?? "/", { replace: true })
  }
}

function SignInForm() {
  const [username, setUsername] = useState("")
  const [password, setPassword] = useState("")
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const finish = useFinish()
  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await api.post("/auth/login", { username, password })
      await finish()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't reach the server")
    } finally {
      setBusy(false)
    }
  }
  return (
    <form onSubmit={submit} className="space-y-4 rounded-lg border border-border bg-card p-5">
      <h1 className="sr-only">Sign in</h1>
      <div className="space-y-1.5">
        <Label htmlFor="username">Username</Label>
        <Input id="username" autoComplete="username" autoFocus value={username} onChange={(e) => setUsername(e.target.value)} required />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="password">Password</Label>
        <Input id="password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
      </div>
      {error && <p role="alert" className="text-[13px] text-bad">{error}</p>}
      <Button type="submit" className="w-full" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</Button>
    </form>
  )
}

function SetupForm() {
  const [code, setCode] = useState("")
  const [username, setUsername] = useState("")
  const [password, setPassword] = useState("")
  const [again, setAgain] = useState("")
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const finish = useFinish()
  const qc = useQueryClient()
  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    if (password !== again) {
      setError("The two passwords don't match.")
      return
    }
    setBusy(true)
    try {
      await api.post("/setup", { code, username, password })
      await finish("/setup?welcome=1") // the first admin goes straight on to connecting databases and a model
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        await qc.invalidateQueries({ queryKey: ["setup"] }) // someone finished setup: show sign-in
        return
      }
      setError(err instanceof ApiError ? err.message : "Couldn't reach the server")
    } finally {
      setBusy(false)
    }
  }
  return (
    <form onSubmit={submit} className="space-y-4 rounded-lg border border-border bg-card p-5">
      <h1 className="sr-only">Create the first admin</h1>
      <div className="space-y-1.5">
        <Label htmlFor="setup-code">Setup code</Label>
        <Input
          id="setup-code"
          autoComplete="one-time-code"
          autoFocus
          spellCheck={false}
          placeholder="XXXX-XXXX-XXXX"
          value={code}
          onChange={(e) => setCode(e.target.value)}
          aria-describedby="setup-code-help"
          required
        />
        <p id="setup-code-help" className="text-[13px] text-muted-foreground">
          Printed by <code>amigo serve</code> in its terminal (or the container's logs).
        </p>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="username">Username</Label>
        <Input id="username" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="password">Password</Label>
        <Input
          id="password"
          type="password"
          autoComplete="new-password"
          minLength={12}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          aria-describedby="password-help"
          required
        />
        <p id="password-help" className="text-[13px] text-muted-foreground">At least 12 characters.</p>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="password-again">Password again</Label>
        <Input id="password-again" type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} required />
      </div>
      <p className="text-[13px] text-muted-foreground">
        This account gets every role. Add everyone else on the Admin page.
      </p>
      {error && <p role="alert" className="text-[13px] text-bad">{error}</p>}
      <Button type="submit" className="w-full" disabled={busy}>{busy ? "Creating…" : "Create admin and sign in"}</Button>
    </form>
  )
}
