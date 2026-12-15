// Shiki, loaded once and only with what we use: SQL, a light and a dark theme.
import { createHighlighterCore, type HighlighterCore } from "shiki/core"
import { createJavaScriptRegexEngine } from "shiki/engine/javascript"

let highlighter: Promise<HighlighterCore> | null = null

export function sqlToHtml(code: string): Promise<string> {
  highlighter ??= createHighlighterCore({
    themes: [import("shiki/themes/github-light-default.mjs"), import("shiki/themes/github-dark-default.mjs")],
    langs: [import("shiki/langs/sql.mjs")],
    engine: createJavaScriptRegexEngine(),
  })
  return highlighter.then((h) =>
    h.codeToHtml(code, { lang: "sql", themes: { light: "github-light-default", dark: "github-dark-default" }, defaultColor: "light" }),
  )
}
