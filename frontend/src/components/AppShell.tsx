import { Link, NavLink, Outlet, useNavigate } from "react-router"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { LogOut, Moon, Sun } from "lucide-react"
import { api } from "@/lib/api"
import type { Me } from "@/lib/types"
import { setTheme, useTheme } from "@/lib/theme"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import { Logo } from "@/components/Logo"

export function useMe() {
  return useQuery({ queryKey: ["me"], queryFn: () => api.get<Me>("/me"), retry: false, staleTime: 60_000 })
}

export function AppShell() {
  const { data: me } = useMe()
  const theme = useTheme()
  const qc = useQueryClient()
  const nav = useNavigate()
  const logout = async () => {
    await api.post("/auth/logout").catch(() => undefined)
    qc.clear()
    nav("/login")
  }
  const link = ({ isActive }: { isActive: boolean }) =>
    cn("shrink-0 rounded-md px-1.5 py-1 text-[13px] sm:px-2 outline-none focus-visible:ring-2 focus-visible:ring-ring", isActive ? "bg-muted text-foreground" : "text-muted-foreground hover:text-foreground")
  return (
    <div className="flex min-h-dvh flex-col">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:m-2 focus:rounded focus:bg-card focus:px-3 focus:py-2">Skip to content</a>
      <header className="sticky top-0 z-30 border-b border-border bg-background/90 backdrop-blur supports-[backdrop-filter]:bg-background/75">
        <div className="mx-auto flex h-12 max-w-[1600px] items-center gap-2 px-4 sm:gap-4">
          <Link to="/" aria-label="Amigo home" className="flex items-center gap-2 font-semibold tracking-tight outline-none focus-visible:ring-2 focus-visible:ring-ring rounded">
            <Logo size={24} />
            <span className="hidden sm:inline">Amigo</span>
          </Link>
          <nav aria-label="Main" className="flex min-w-0 items-center gap-0.5 overflow-x-auto sm:gap-1">
            <NavLink to="/" end className={link}>Runs</NavLink>
            <NavLink to="/verify" className={link}>Verify</NavLink>
            <NavLink to="/evals" className={link}>Evals</NavLink>
            <NavLink to="/audit" className={link}>Audit log</NavLink>
            {me?.roles.includes("admin") && <NavLink to="/admin" className={link}>Admin</NavLink>}
          </nav>
          <div className="ml-auto flex items-center gap-2">
            {me && (
              <span className="hidden text-[12px] text-muted-foreground sm:inline">
                <span className="text-foreground">{me.username}</span> · {me.roles.join(", ")}
              </span>
            )}
            <Button variant="ghost" size="icon-sm" aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
              onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>
              {theme === "dark" ? <Sun /> : <Moon />}
            </Button>
            <Button variant="ghost" size="icon-sm" aria-label="Log out" onClick={logout}><LogOut /></Button>
          </div>
        </div>
      </header>
      <main id="main" className="flex min-h-0 flex-1 flex-col">
        <Outlet />
      </main>
    </div>
  )
}
