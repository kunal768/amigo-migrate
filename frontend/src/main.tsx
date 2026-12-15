import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { Toaster } from "sonner"
import "./index.css"
import { TooltipProvider } from "@/components/ui/tooltip"
import { AppShell, useMe } from "@/components/AppShell"
import { LoginPage } from "@/pages/LoginPage"
import { RunDetailPage } from "@/pages/RunDetailPage"
import { RunsPage } from "@/pages/RunsPage"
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
  if (me.isError) return <Navigate to="/login" state={{ from: loc.pathname }} replace />
  return children
}

function Coming({ what }: { what: string }) {
  return <p className="mx-auto w-full max-w-[1600px] px-4 py-6 text-muted-foreground">{what} arrives in a later build step.</p>
}

function App() {
  const theme = useTheme()
  return (
    <>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route element={<RequireAuth><AppShell /></RequireAuth>}>
          <Route index element={<RunsPage />} />
          <Route path="runs/:id" element={<RunDetailPage />} />
          <Route path="audit" element={<Coming what="The audit log" />} />
          <Route path="admin/*" element={<Coming what="Admin" />} />
          <Route path="*" element={<Coming what="This page" />} />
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
