import { Button } from '@/components/ui/button'

// Placeholder for M0. Real pages arrive in M5 (see PLAN.md, "UI spec").
export default function App() {
  return (
    <main className="min-h-screen bg-background text-foreground flex items-center justify-center p-4">
      <div className="space-y-3 text-center">
        <h1 className="text-xl font-semibold tracking-tight">Amigo</h1>
        <p className="text-sm text-muted-foreground">Migration harness. UI arrives in M5.</p>
        <Button disabled>New run</Button>
      </div>
    </main>
  )
}
