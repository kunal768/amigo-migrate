import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { Toaster } from "sonner"
import "./index.css"
import { TooltipProvider } from "@/components/ui/tooltip"
import { AppShell, useMe } from "@/components/AppShell"
import { LoginPage } from "@/pages/LoginPage"
import { HomePage } from "@/pages/HomePage"
import { RunDetailPage } from "@/pages/RunDetailPage"
import { RunsPage } from "@/pages/RunsPage"
import { NewRunPage } from "@/pages/NewRunPage"
import { AuditPage } from "@/pages/AuditPage"
import { VerifyPage } from "@/pages/VerifyPage"
import { VerifyDetailPage } from "@/pages/VerifyDetailPage"
import { EvalsPage } from "@/pages/EvalsPage"
import { EvalDetailPage } from "@/pages/EvalDetailPage"
import { AdminPage } from "@/pages/AdminPage"
import { useTheme } from "@/lib/theme"
import { ApiError } from "@/lib/api"

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: (n, e) => !(e instanceof ApiError && [401, 403, 404].includes(e.status)) && n < 2, refetchOnWindowFocus: false },
  },
})

function RequireAuth({ children }: { children: React.ReactNode }) {
  const me = useMe()
  const loc = useLocation()
  if (me.isLoading) return null
  if (me.isError) {
    // Signed out: the front page introduces Amigo; any other page goes to sign-in and comes back after.
    if (loc.pathname === "/") return <HomePage />
    return <Navigate to="/login" state={{ from: loc.pathname }} replace />
  }
  return children
}

function NotFound() {
  return <p className="mx-auto w-full max-w-[1600px] px-4 py-6 text-muted-foreground">There's nothing here. Go back to the runs list.</p>
}

function App() {
  const theme = useTheme()
  return (
    <>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route element={<RequireAuth><AppShell /></RequireAuth>}>
          <Route index element={<RunsPage />} />
          <Route path="runs/new" element={<NewRunPage />} />
          <Route path="runs/:id" element={<RunDetailPage />} />
          <Route path="verify" element={<VerifyPage />} />
          <Route path="verify/:id" element={<VerifyDetailPage />} />
          <Route path="evals" element={<EvalsPage />} />
          <Route path="evals/:id" element={<EvalDetailPage />} />
          <Route path="audit" element={<AuditPage />} />
          <Route path="admin/*" element={<AdminPage />} />
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>
      <Toaster theme={theme} position="bottom-right" richColors closeButton />
    </>
  )
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <TooltipProvider delay={300}>
        <BrowserRouter>
          <App />
        </BrowserRouter>
      </TooltipProvider>
    </QueryClientProvider>
  </StrictMode>,
)
