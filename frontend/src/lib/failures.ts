// Failure reasons, in words a person can act on. Shown at the top of a failed run.

export interface ReasonText {
  title: string
  action: string
}

const REASONS: Record<string, ReasonText> = {
  tool_calls_as_text: {
    title: "The model wrote its tool calls as plain text",
    action:
      "This endpoint doesn't return OpenAI-format tool calls. Set its tool call format to text_json so Amigo reads them from the reply, or turn tool calls off for it (fenced-SQL mode), or start the run with tools turned off.",
  },
  attempts_exhausted: {
    title: "Every attempt failed the checks",
    action:
      "Open the failed checks to see what the transforms got wrong. A stronger model, a clearer task description, or more attempts may help.",
  },
  budget_tokens: { title: "The token budget ran out", action: "Raise the run's token budget, or use a cheaper endpoint." },
  budget_cost: { title: "The cost budget ran out", action: "Raise the run's cost budget, or use a cheaper endpoint." },
  budget_wall_clock: {
    title: "The run took longer than its time budget",
    action: "Raise the wall-clock budget, or use a faster endpoint.",
  },
  budget_context: {
    title: "The prompt no longer fits the model's context window",
    action: "Use an endpoint with a larger context window.",
  },
  target_busy: {
    title: "The target is busy with another run",
    action: "Another run's load is waiting for approval or was interrupted. Approve, reject or abandon it first.",
  },
}

export function describeFailure(reason: string | null): ReasonText {
  if (!reason) return { title: "The run failed", action: "See the timeline for details." }
  return REASONS[reason] ?? { title: `The run failed: ${reason.replaceAll("_", " ")}`, action: "See the timeline for details." }
}
