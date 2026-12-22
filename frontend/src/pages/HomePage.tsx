import { Link } from "react-router"
import { useQuery } from "@tanstack/react-query"
import { BookOpen, CheckCircle2, Layers, ScrollText } from "lucide-react"
import { api } from "@/lib/api"
import { buttonVariants } from "@/components/ui/button"
import { Logo } from "@/components/Logo"

const DOCS_URL = "https://github.com/kunal768/amigo-migrate/blob/main/docs/getting-started.md"

const POINTS = [
  { icon: Layers, title: "Loaded in chunks, off to the side", text: "Rows go into a shadow copy of the target. The live schema isn't touched until someone approves." },
  { icon: CheckCircle2, title: "Checked by plain code", text: "Every chunk is compared with the source by counts and hashes. A model writes the transform; it never grades it." },
  { icon: ScrollText, title: "A person decides", text: "Cutover and rollback need an approver, and every action is in the audit log." },
]

/** What a signed-out visitor sees first: what Amigo is, then sign in (or, on a new install, set it up). */
export function HomePage() {
  const setup = useQuery({ queryKey: ["setup"], queryFn: () => api.get<{ needed: boolean }>("/setup"), retry: false })
  const needed = setup.data?.needed === true
  return (
    <main id="main" className="mx-auto flex min-h-dvh w-full max-w-3xl flex-col justify-center gap-10 px-4 py-12">
      <section className="space-y-5">
        <div className="flex items-center gap-3">
          <Logo size={48} />
          <h1 className="text-3xl font-semibold tracking-tight">Amigo</h1>
        </div>
        <p className="max-w-xl text-lg text-muted-foreground">
          Data migrations you can trust: an AI writes the transform, plain code checks every chunk against the source,
          and nothing goes live until a person approves it.
        </p>
        <div className="flex flex-wrap gap-3">
          {setup.isPending ? null : (
            <Link to="/login" className={buttonVariants({ size: "lg" })}>{needed ? "Set up Amigo" : "Sign in"}</Link>
          )}
          <a href={DOCS_URL} target="_blank" rel="noreferrer" className={buttonVariants({ variant: "outline", size: "lg" })}>
            <BookOpen aria-hidden /> Read the docs
          </a>
        </div>
        {needed && (
          <p className="text-[13px] text-muted-foreground">
            New install: you'll need the setup code that <code>amigo serve</code> printed in its terminal.
          </p>
        )}
      </section>
      <ul className="grid gap-4 sm:grid-cols-3">
        {POINTS.map(({ icon: Icon, title, text }) => (
          <li key={title} className="space-y-1.5 rounded-lg border border-border bg-card p-4">
            <Icon className="size-5 text-primary" aria-hidden />
            <h2 className="text-[14px] font-medium">{title}</h2>
            <p className="text-[13px] text-muted-foreground">{text}</p>
          </li>
        ))}
      </ul>
    </main>
  )
}
