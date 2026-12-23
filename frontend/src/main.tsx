import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import { BrowserRouter, HashRouter, Navigate, Route, Routes, useLocation } from "react-router"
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
import { SetupPage } from "@/pages/SetupPage"
import { ContractsPage } from "@/pages/ContractsPage"
import { DdlReviewPage } from "@/pages/DdlReviewPage"
import { ReviewPage } from "@/pages/ReviewPage"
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

/** The front page for someone already signed in (Help, About Amigo). It reads the session itself; the
 *  signed-out front page inside RequireAuth must not, or the failed session check would refetch forever. */
function Welcome() {
  const me = useMe()
  return <HomePage signedIn={me.isSuccess} />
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
        <Route path="/welcome" element={<Welcome />} />
        <Route element={<RequireAuth><AppShell /></RequireAuth>}>
          <Route index element={<RunsPage />} />
          <Route path="runs/new" element={<NewRunPage />} />
          <Route path="runs/:id" element={<RunDetailPage />} />
          <Route path="contracts" element={<ContractsPage />} />
          <Route path="contracts/:name" element={<ReviewPage />} />
          <Route path="contracts/:name/ddl" element={<DdlReviewPage />} />
          <Route path="verify" element={<VerifyPage />} />
          <Route path="verify/:id" element={<VerifyDetailPage />} />
          <Route path="evals" element={<EvalsPage />} />
          <Route path="evals/:id" element={<EvalDetailPage />} />
          <Route path="audit" element={<AuditPage />} />
          <Route path="admin/*" element={<AdminPage />} />
          <Route path="setup" element={<SetupPage />} />
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>
      <Toaster theme={theme} position="bottom-right" richColors closeButton />
    </>
  )
}

// The clickable preview (npm run build:demo) is served from a plain file host, so it routes by hash.
const Router = import.meta.env.VITE_DEMO ? HashRouter : BrowserRouter

function DemoBanner() {
  return (
    <p className="bg-primary px-4 py-1.5 text-center text-[13px] text-primary-foreground">
      Preview with sample data. Nothing is saved or sent anywhere. The setup code is AMIGO-2024.
    </p>
  )
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <TooltipProvider delay={300}>
        <Router>
          {import.meta.env.VITE_DEMO && <DemoBanner />}
          <App />
        </Router>
      </TooltipProvider>
    </QueryClientProvider>
  </StrictMode>,
)
