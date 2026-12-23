import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router"
import { Menu } from "@base-ui/react/menu"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { BookOpen, CircleHelp, Compass, Home, LogOut, Moon, Sun } from "lucide-react"
import { api } from "@/lib/api"
import type { Me } from "@/lib/types"
import { setTheme, useTheme } from "@/lib/theme"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import { Logo } from "@/components/Logo"
import { useOnboarding } from "@/lib/onboarding"
import { startReviewTour, startTour } from "@/lib/tour"

const GUIDE = "https://github.com/kunal768/amigo-migrate/blob/main/docs/getting-started.md"

export function useMe() {
  return useQuery({ queryKey: ["me"], queryFn: () => api.get<Me>("/me"), retry: false, staleTime: 60_000 })
}

export function AppShell() {
  const { data: me } = useMe()
  const theme = useTheme()
  const qc = useQueryClient()
  const nav = useNavigate()
  const loc = useLocation()
  const onboarding = useOnboarding()
  const setupOpen = onboarding.data && !onboarding.data.steps.slice(0, 4).every((s) => s.done)
  const tour = () => {
    if (/^\/contracts\/[^/]+$/.test(loc.pathname)) startReviewTour() // the Review screen has its own tour
    else if (loc.pathname !== "/") { nav("/"); setTimeout(startTour, 400) } else startTour()
  }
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
            <NavLink to="/contracts" className={link} data-tour="nav-contracts">Contracts</NavLink>
            <NavLink to="/verify" className={link} data-tour="nav-verify">Verify</NavLink>
            <NavLink to="/evals" className={link} data-tour="nav-evals">Evals</NavLink>
            <NavLink to="/audit" className={link} data-tour="nav-audit">Audit log</NavLink>
            {me?.roles.includes("admin") && <NavLink to="/admin" className={link} data-tour="nav-admin">Admin</NavLink>}
            <NavLink to="/setup" className={link} data-tour="nav-setup">
              <span className="inline-flex items-center gap-1.5">Setup{setupOpen && <span className="size-1.5 rounded-full bg-primary" aria-label="unfinished" />}</span>
            </NavLink>
          </nav>
          <div className="ml-auto flex items-center gap-2">
            {me && (
              <span className="hidden text-[12px] text-muted-foreground sm:inline">
                <span className="text-foreground">{me.username}</span> · {me.roles.join(", ")}
              </span>
            )}
            <Menu.Root>
              <Menu.Trigger data-tour="help" aria-label="Help" className="grid size-7 place-items-center rounded-md text-muted-foreground outline-none hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
                <CircleHelp className="size-4" />
              </Menu.Trigger>
              <Menu.Portal>
                <Menu.Positioner sideOffset={6} align="end" className="z-50">
                  <Menu.Popup className="min-w-52 rounded-lg border border-border bg-popover p-1 text-[13px] text-popover-foreground shadow-md outline-none">
                    <Menu.Item onClick={tour} className="flex cursor-default items-center gap-2 rounded-md px-2.5 py-2 outline-none data-highlighted:bg-muted"><Compass className="size-4" /> Take the tour</Menu.Item>
                    <Menu.Item onClick={() => nav("/setup")} className="flex cursor-default items-center gap-2 rounded-md px-2.5 py-2 outline-none data-highlighted:bg-muted"><CircleHelp className="size-4" /> Setup</Menu.Item>
                    <Menu.Item onClick={() => nav("/welcome")} className="flex cursor-default items-center gap-2 rounded-md px-2.5 py-2 outline-none data-highlighted:bg-muted"><Home className="size-4" /> About Amigo</Menu.Item>
                    <Menu.Item onClick={() => window.open(GUIDE, "_blank", "noopener")} className="flex cursor-default items-center gap-2 rounded-md px-2.5 py-2 outline-none data-highlighted:bg-muted"><BookOpen className="size-4" /> Getting started guide</Menu.Item>
                  </Menu.Popup>
                </Menu.Positioner>
              </Menu.Portal>
            </Menu.Root>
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
