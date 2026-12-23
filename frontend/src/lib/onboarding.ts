import { useQuery } from "@tanstack/react-query"
import { api } from "@/lib/api"

export type StepId = "connections" | "model" | "describe" | "contract" | "first_run"

export interface Onboarding {
  ready: boolean
  steps: {
    id: StepId
    title: string
    done: boolean
    detail: Record<string, unknown>
    problems?: Record<string, string> // connections whose last test failed, with what it said
  }[]
}

/** What a new install still needs before its first run. Refreshed after every change on the setup page. */
export function useOnboarding() {
  return useQuery({ queryKey: ["onboarding"], queryFn: () => api.get<Onboarding>("/onboarding"), staleTime: 10_000 })
}

export interface SourceInfo { kind: "postgres" | "mongodb"; database: string | null; config: string }

/** What the project reads from: the [source] table of its checker config, as the describe step reports it. */
export function sourceOf(data: Onboarding): SourceInfo {
  const d = data.steps.find((s) => s.id === "describe")?.detail ?? {}
  return {
    kind: d.source_kind === "mongodb" ? "mongodb" : "postgres",
    database: typeof d.source_database === "string" ? d.source_database : null,
    config: typeof d.config === "string" ? d.config : "migration",
  }
}

const ENGINE = { postgres: "PostgreSQL", mongodb: "MongoDB" } as const

/** Plain words for what each step still needs, shown on the checklist. */
export function stepHint(step: Onboarding["steps"][number]): string {
  const d = step.detail
  switch (step.id) {
    case "connections": {
      const problems = Object.entries(step.problems ?? {})
      if (problems.length) {
        const [name, message] = problems[0]
        return `${SLOT_NAMES[name] ?? name} failed its last test: ${message}`
      }
      const missing = Object.entries(d).filter(([, ok]) => !ok).map(([name]) => SLOT_NAMES[name] ?? name)
      return missing.length ? `Still to connect: ${missing.join(", ")}.` : "All databases are connected."
    }
    case "model":
      if (d.error) return "The models file has an error. Open the model step to see it."
      if (d.needs_key) return `${String(d.default_endpoint)} needs an API key.`
      if (!d.tested) return `New runs use ${String(d.default_endpoint)}. Test it to check that it answers.`
      return `New runs use ${String(d.default_endpoint)} (${String(d.model)}), and it answered its test.`
    case "describe": {
      const engine = ENGINE[d.source_kind === "mongodb" ? "mongodb" : "postgres"]
      const from = d.source_kind === "mongodb" && d.source_database ? `${engine} (${String(d.source_database)})` : engine
      if (d.draft && !(Number(d.tables) > 0 && !d.error)) return `A draft of ${String(d.config)} is waiting for review.`
      if (d.error) return `Write what the migration should do, and a model drafts the contract. (configs/${String(d.config)}.toml: ${String(d.error).split("\n")[0]})`
      return step.done ? `${String(d.tables)} table${d.tables === 1 ? "" : "s"} in ${String(d.config)}.toml, read from ${from}.` : "Write what the migration should do, and a model drafts the contract."
    }
    case "contract":
      if (step.done) return `${String(d.config)} was approved by ${String(d.approved_by)}.`
      if (d.draft) return `Review the draft of ${String(d.config)}, then an approver approves it.`
      if (d.ddl_pending) return d.ddl_draft ? `The target DDL of ${String(d.config)} is waiting for review.` : `The contract is approved; draft the target's tables from it, then an approver approves them.`
      return String(d.problem ?? "An approver approves the contract before any run uses it.")
    case "first_run":
      return step.done ? "You've started a run." : "A dry run loads a sample into staging and never touches the target."
  }
}

export const SLOT_NAMES: Record<string, string> = {
  source: "the source", source_mongodb: "the MongoDB source", staging: "staging (loader login)",
  staging_read: "staging (checker login)", target_read: "target (checker login)", target_write: "target (loader login)",
}
