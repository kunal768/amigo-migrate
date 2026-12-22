import { Link } from "react-router"
import { ArrowRight, Circle, CircleCheck } from "lucide-react"
import { stepHint, useOnboarding } from "@/lib/onboarding"
import { useMe } from "@/components/AppShell"
import { buttonVariants } from "@/components/ui/button"
import { cn } from "@/lib/utils"

/** Shown until a new install can start its first run: what's done, what's left, and one button to finish. */
export function SetupChecklist({ className }: { className?: string }) {
  const { data } = useOnboarding()
  const { data: me } = useMe()
  // Shown until the install can run and has run once. After that an untested model is the Setup page's business.
  const ranOnce = data?.steps.find((s) => s.id === "first_run")?.done
  if (!data || (data.ready && ranOnce)) return null
  const admin = me?.roles.includes("admin")
  const done = data.steps.filter((s) => s.done).length
  return (
    <section aria-labelledby="checklist-h" data-tour="checklist" data-testid="setup-checklist"
      className={cn("rounded-xl border border-primary/30 bg-primary/[0.04] p-5", className)}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="checklist-h" className="text-base font-semibold">
            {data.ready ? "You're ready for a first run" : "Finish setting up Amigo"}
          </h2>
          <p className="mt-0.5 text-[13px] text-muted-foreground">
            {done} of {data.steps.length} done.{" "}
            {data.ready ? "Start with a dry run: it loads a sample into staging and leaves the target alone."
              : admin ? "Runs need these first. It takes a few minutes." : "Runs need these first. An admin can finish them."}
          </p>
        </div>
        {admin && !data.ready && (
          <Link to="/setup" className={buttonVariants({ size: "lg" })}>Continue setup <ArrowRight /></Link>
        )}
        {data.ready && (
          <Link to="/runs/new?dry=1" className={buttonVariants({ size: "lg" })}>Start a dry run <ArrowRight /></Link>
        )}
      </div>
      <ol className="mt-4 grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
        {data.steps.map((s, i) => (
          <li key={s.id} className="flex gap-2.5 rounded-lg border border-border bg-card p-3">
            {s.done ? <CircleCheck className="mt-0.5 size-4 shrink-0 text-ok" aria-label="done" />
              : <Circle className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-label="not done" />}
            <div className="min-w-0">
              <p className="text-[13px] font-medium">{i + 1}. {s.title}</p>
              <p className="mt-0.5 text-[12px] text-muted-foreground">{stepHint(s)}</p>
            </div>
          </li>
        ))}
      </ol>
    </section>
  )
}
