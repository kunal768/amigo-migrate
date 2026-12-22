import { Link } from "react-router"
import { useQuery } from "@tanstack/react-query"
import {
  ArrowRight, BookOpen, Boxes, CircleCheck, Database, EyeOff, FileCode, FolderGit2, GitCompare, Layers,
  ListChecks, Moon, ScrollText, ShieldCheck, Sun, UserCheck, Users,
} from "lucide-react"
import { api } from "@/lib/api"
import { setTheme, useTheme } from "@/lib/theme"
import { cn } from "@/lib/utils"
import { Logo } from "@/components/Logo"

/** Scroll to a section of this page without touching the address, so it also works where routes live after the #. */
function jump(id: string) {
  return (e: React.MouseEvent) => {
    e.preventDefault()
    document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" })
  }
}

const DOCS_URL = "https://github.com/kunal768/amigo-migrate/blob/main/docs/getting-started.md"
const REPO_URL = "https://github.com/kunal768/amigo-migrate"
const DEMO_URL = "https://github.com/kunal768/amigo-migrate/blob/main/docs/demo.md"

const cta = "inline-flex h-12 items-center justify-center gap-2 rounded-lg px-6 text-base font-medium outline-none transition-colors focus-visible:ring-3 focus-visible:ring-ring/50"
const primary = cn(cta, "bg-primary text-primary-foreground hover:bg-primary/90")
const outline = cn(cta, "border border-border bg-card text-foreground hover:bg-muted")

const PROBLEMS = [
  { title: "A model can write the migration in minutes", text: "Reviewing it line by line takes days, and the review is where mistakes slip through." },
  { title: "The bugs that matter are silent", text: "A join that drops 0.3% of orders, a time zone shifted by an hour, a NULL turned into an empty string. Every test on ten rows passes." },
  { title: "Production is the worst place to find out", text: "After cutover, a missing row is a support ticket, a wrong invoice or an audit finding, and rolling back is a project of its own." },
]

const STEPS = [
  { icon: FileCode, title: "Describe", text: "List the tables, the column mapping and the rules that must hold, such as totals that match. That's the checker's config, not a prompt." },
  { icon: Boxes, title: "Write", text: "A model writes the transform in SQL or Python. When a check fails, it gets the failure and tries again." },
  { icon: Layers, title: "Load and check", text: "Rows load in chunks into a shadow copy. Each chunk is compared with the source by counts and hashes computed in the database." },
  { icon: UserCheck, title: "Approve", text: "A person reads the report and approves the cutover, which swaps the copy in. Rolling back swaps the old one back." },
]

const TRUST = [
  { icon: GitCompare, title: "The model never grades its own work", text: "Every check is plain code. Two checkers, in Python and Go, must produce the same report." },
  { icon: EyeOff, title: "Sensitive columns stay private", text: "Tagged columns never reach a model, and only roles an admin allows can see raw values, one row at a time." },
  { icon: ShieldCheck, title: "Read-only where it should be", text: "Amigo checks that the roles it reads with really are read-only before it uses them." },
  { icon: Users, title: "Separation of duties", text: "By default the person who starts a run can't approve it. Every action is in the audit log." },
]

const WORKS_WITH = [
  { label: "Reads from", items: ["PostgreSQL", "MongoDB"] },
  { label: "Writes to", items: ["PostgreSQL"] },
  { label: "Models", items: ["Ollama", "vLLM", "Claude", "Any OpenAI-compatible API"] },
  { label: "Runs with", items: ["pip", "Docker"] },
]

/** What a signed-out visitor sees first: the website. What Amigo is, why it exists, how it works. */
export function HomePage({ signedIn = false }: { signedIn?: boolean }) {
  const setup = useQuery({ queryKey: ["setup"], queryFn: () => api.get<{ needed: boolean }>("/setup"), retry: false })
  const needed = setup.data?.needed === true
  const theme = useTheme()
  const start = signedIn ? "Open Amigo" : needed ? "Set up Amigo" : "Sign in"
  const startTo = signedIn ? "/" : "/login"
  return (
    <div className="min-h-dvh bg-background text-foreground">
      <header className="sticky top-0 z-30 border-b border-border/60 bg-background/85 backdrop-blur">
        <nav aria-label="Site" className="mx-auto flex h-16 max-w-6xl items-center gap-6 px-5">
          <Link to="/" className="flex items-center gap-2.5 text-lg font-semibold tracking-tight">
            <Logo size={30} /> Amigo
          </Link>
          <div className="hidden items-center gap-5 text-[15px] text-muted-foreground md:flex">
            <a href="#why" onClick={jump("why")} className="hover:text-foreground">Why</a>
            <a href="#how" onClick={jump("how")} className="hover:text-foreground">How it works</a>
            <a href="#trust" onClick={jump("trust")} className="hover:text-foreground">Safety</a>
            <a href={DOCS_URL} target="_blank" rel="noreferrer" className="hover:text-foreground">Docs</a>
          </div>
          <div className="ml-auto flex items-center gap-2">
            <button type="button" aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
              onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
              className="grid size-10 place-items-center rounded-lg text-muted-foreground outline-none hover:bg-muted hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50">
              {theme === "dark" ? <Sun className="size-5" /> : <Moon className="size-5" />}
            </button>
            <a href={REPO_URL} target="_blank" rel="noreferrer" aria-label="Amigo on GitHub"
              className="hidden size-10 place-items-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground sm:grid">
              <FolderGit2 className="size-5" />
            </a>
            {!setup.isPending && <Link to={startTo} className={cn(primary, "h-10 px-4 text-[15px]")}>{start}</Link>}
          </div>
        </nav>
      </header>

      <main id="main">
        <section className="mx-auto max-w-6xl px-5 pt-16 pb-14 sm:pt-24">
          <p className="text-[13px] font-semibold tracking-[0.14em] text-primary uppercase">Open source · Apache-2.0 · Proof before cutover</p>
          <h1 className="mt-4 max-w-4xl text-4xl leading-[1.1] font-semibold tracking-tight sm:text-6xl">
            Let AI write the migration.<br />Make it prove every row.
          </h1>
          <p className="mt-6 max-w-2xl text-lg leading-relaxed text-muted-foreground sm:text-xl">
            Amigo is a harness for data migrations from PostgreSQL or MongoDB into PostgreSQL. A language model writes
            the transform, plain code checks every chunk against the source, and nothing reaches production until the
            checks pass and a person approves it.
          </p>
          <div className="mt-8 flex flex-wrap gap-3">
            {!setup.isPending && <Link to={startTo} className={primary}>{start} <ArrowRight className="size-5" /></Link>}
            <a href={DOCS_URL} target="_blank" rel="noreferrer" className={outline}><BookOpen className="size-5" /> Read the docs</a>
          </div>
          {needed && !signedIn && (
            <p className="mt-4 text-[15px] text-muted-foreground">
              New install: have the setup code that <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-[14px]">amigo serve</code> printed in its terminal ready.
            </p>
          )}
          <dl className="mt-14 grid gap-6 border-y border-border py-8 sm:grid-cols-3">
            {[
              ["7 of 7", "planted bugs caught by the checker, in every CI run"],
              ["2", "independent checkers that must agree, check by check"],
              ["0", "rows written to production before a person approves"],
            ].map(([n, label]) => (
              <div key={label} className="flex flex-col-reverse">
                <dt className="mt-1 text-[15px] text-muted-foreground">{label}</dt>
                <dd className="text-4xl font-semibold tracking-tight">{n}</dd>
              </div>
            ))}
          </dl>
        </section>

        <section id="why" className="scroll-mt-20 border-t border-border bg-card/60">
          <div className="mx-auto max-w-6xl px-5 py-20">
            <h2 className="text-3xl font-semibold tracking-tight sm:text-4xl">Why Amigo</h2>
            <p className="mt-3 max-w-2xl text-lg text-muted-foreground">
              Language models are good at writing transforms. What they can't give you is proof that the result is right.
            </p>
            <div className="mt-10 grid gap-5 md:grid-cols-3">
              {PROBLEMS.map((p) => (
                <article key={p.title} className="rounded-xl border border-border bg-background p-6">
                  <h3 className="text-lg font-semibold">{p.title}</h3>
                  <p className="mt-2 text-[15px] leading-relaxed text-muted-foreground">{p.text}</p>
                </article>
              ))}
            </div>
            <p className="mt-8 max-w-3xl text-lg">
              Amigo keeps the speed and adds the proof: the model writes, the checker verifies every chunk against the
              source, and a person decides.
            </p>
          </div>
        </section>

        <section id="how" className="mx-auto max-w-6xl scroll-mt-20 px-5 py-20">
          <h2 className="text-3xl font-semibold tracking-tight sm:text-4xl">How it works</h2>
          <ol className="mt-10 grid gap-5 md:grid-cols-2 lg:grid-cols-4">
            {STEPS.map(({ icon: Icon, title, text }, i) => (
              <li key={title} className="rounded-xl border border-border bg-card p-6">
                <div className="flex items-center gap-3">
                  <span className="grid size-10 place-items-center rounded-lg bg-primary/10 text-primary"><Icon className="size-5" aria-hidden /></span>
                  <span className="text-[13px] font-medium text-muted-foreground">Step {i + 1}</span>
                </div>
                <h3 className="mt-4 text-lg font-semibold">{title}</h3>
                <p className="mt-2 text-[15px] leading-relaxed text-muted-foreground">{text}</p>
              </li>
            ))}
          </ol>
          <figure className="mt-12 overflow-hidden rounded-xl border border-border bg-card shadow-sm">
            <img src={`${import.meta.env.BASE_URL}home/run-awaiting-approval.png`}
              alt="A run waiting for approval: every chunk checked, the report and the approve button"
              className="w-full" loading="lazy" />
            <figcaption className="border-t border-border px-5 py-3 text-[14px] text-muted-foreground">
              A run waiting for approval. Each square is a chunk that was loaded and checked.{" "}
              <a href={DEMO_URL} target="_blank" rel="noreferrer" className="text-primary underline underline-offset-2">Watch a caught mistake in the demo</a>.
            </figcaption>
          </figure>
        </section>

        <section id="trust" className="scroll-mt-20 border-t border-border bg-card/60">
          <div className="mx-auto max-w-6xl px-5 py-20">
            <h2 className="text-3xl font-semibold tracking-tight sm:text-4xl">Built so you can trust the result</h2>
            <div className="mt-10 grid gap-5 sm:grid-cols-2">
              {TRUST.map(({ icon: Icon, title, text }) => (
                <article key={title} className="flex gap-4 rounded-xl border border-border bg-background p-6">
                  <Icon className="mt-0.5 size-6 shrink-0 text-primary" aria-hidden />
                  <div>
                    <h3 className="text-lg font-semibold">{title}</h3>
                    <p className="mt-1.5 text-[15px] leading-relaxed text-muted-foreground">{text}</p>
                  </div>
                </article>
              ))}
            </div>
          </div>
        </section>

        <section className="mx-auto grid max-w-6xl gap-10 px-5 py-20 lg:grid-cols-2">
          <div className="min-w-0">
            <h2 className="text-3xl font-semibold tracking-tight sm:text-4xl">Works with what you have</h2>
            <dl className="mt-6 space-y-3" data-testid="works-with">
              {WORKS_WITH.map((g) => (
                <div key={g.label} className="flex flex-wrap items-center gap-2">
                  <dt className="w-28 shrink-0 text-[15px] text-muted-foreground">{g.label}</dt>
                  {g.items.map((w) => <dd key={w} className="rounded-full border border-border bg-card px-3.5 py-1.5 text-[15px]">{w}</dd>)}
                </div>
              ))}
            </dl>
            <p className="mt-6 text-[15px] leading-relaxed text-muted-foreground">
              Use a local model and nothing leaves your network. Tables with sensitive columns can only run on an
              endpoint you mark as internal.
            </p>
          </div>
          <div className="min-w-0">
            <h2 className="text-3xl font-semibold tracking-tight sm:text-4xl">Try it in a minute</h2>
            <pre tabIndex={0} aria-label="Install commands" className="mt-6 overflow-x-auto rounded-xl border border-border bg-card p-5 font-mono text-[14px] leading-7 outline-none focus-visible:ring-3 focus-visible:ring-ring/50"><code>{"pip install amigo-migrate\namigo init my-migration\ncd my-migration\namigo serve"}</code></pre>
            <ul className="mt-5 space-y-2 text-[15px] text-muted-foreground">
              {["Set up the first admin with the code amigo serve prints", "Connect your databases and a model, and test them", "Start a dry run: staging only, production untouched"].map((t) => (
                <li key={t} className="flex gap-2"><CircleCheck className="mt-0.5 size-4 shrink-0 text-ok" aria-hidden />{t}</li>
              ))}
            </ul>
          </div>
        </section>
      </main>

      <footer className="border-t border-border">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-3 px-5 py-8 text-[14px] text-muted-foreground">
          <span className="flex items-center gap-2 text-foreground"><Logo size={20} /> Amigo</span>
          <a href={DOCS_URL} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 hover:text-foreground"><ListChecks className="size-4" /> Getting started</a>
          <a href={REPO_URL} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 hover:text-foreground"><FolderGit2 className="size-4" /> GitHub</a>
          <span className="inline-flex items-center gap-1.5"><ScrollText className="size-4" /> Apache-2.0</span>
          <span className="inline-flex items-center gap-1.5 sm:ml-auto"><Database className="size-4" /> Your data stays on your servers</span>
        </div>
      </footer>
    </div>
  )
}
