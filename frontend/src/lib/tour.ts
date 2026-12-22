import { driver, type DriveStep } from "driver.js"
import "driver.js/dist/driver.css"

const SEEN = "amigo.tour.seen"

/** The guided tour of the app: where runs, checks and settings live. It runs once on its own and can be
 *  replayed from the Help menu. Steps whose element isn't on the page (a role can't see Admin) are skipped. */
export function startTour() {
  const steps: DriveStep[] = [
    { popover: { title: "Welcome to Amigo", description: "A two-minute look around. A model writes your migration, plain code checks every chunk, and a person approves before anything goes live. Use the arrow keys or the buttons; Esc ends the tour." } },
    { element: "[data-tour='checklist']", popover: { title: "Setup checklist", description: "Until the databases, a model and an approved contract are ready, this card shows what's left. It goes away once you've started a run." } },
    { element: "[data-tour='nav-setup']", popover: { title: "Setup", description: "Connect databases, choose and test models, and describe the migration here. You can come back and change them any time." } },
    { element: "[data-tour='nav-contracts']", popover: { title: "Contracts", description: "Write what the migration should do; a model drafts the contract (what the checker checks, and the task for the transform model). You review it item by item, and an approver approves it. Runs use only an approved contract." } },
    { element: "[data-tour='new-run']", popover: { title: "Start a run", description: "Pick the tables, the model and what the model may see. Try a dry run first: it checks a sample in staging and never touches the target." } },
    { element: "[data-tour='runs-list']", popover: { title: "Your runs", description: "Every run, newest first, with how many chunks are loaded and how many checks pass. Open one to watch it live and read its report." } },
    { element: "[data-tour='nav-verify']", popover: { title: "Verify", description: "Check data that's already been moved, without a model. Useful after a migration you ran some other way." } },
    { element: "[data-tour='nav-evals']", popover: { title: "Evals", description: "How models compare on the same migration tasks, so you can pick one with evidence." } },
    { element: "[data-tour='nav-audit']", popover: { title: "Audit log", description: "Who started, approved, rolled back or changed what, and when. Passwords and keys are never recorded." } },
    { element: "[data-tour='nav-admin']", popover: { title: "Admin", description: "Users and roles, API tokens, sensitive column tags and approval rules." } },
    { element: "[data-tour='help']", popover: { title: "Help is here", description: "Replay this tour or open the getting started guide from this menu." } },
  ]
  drive(steps, SEEN)
}

/** The Review screen's own tour: how to read a draft and what approving it does. */
export function startReviewTour() {
  drive([
    { element: "[data-tour='review-header']", popover: { title: "Review a draft", description: "A model drafted this contract from a goal. Nothing runs from it until an approver other than the person who asked for it approves it." } },
    { element: "[data-tour='review-progress']", popover: { title: "What's left", description: "Every item needs a decision: accept it, edit it, or remove it. Items unchanged from the approved contract are already decided." } },
    { element: "[data-tour='review-questions']", popover: { title: "Open questions", description: "What the model couldn't tell from the schemas and the profile. Answer each one; the answers are kept with the approval." } },
    { element: "[data-tour='review-tables']", popover: { title: "Grouped by table", description: "Each item shows the model's reason, and what changed from the approved contract. Edit an expression or a rule in place. Removing a sensitive tag needs an approver, and it's audited." } },
    { element: "[data-tour='review-task']", popover: { title: "The task description", description: "The only part the transform model sees. Edit it so it states every rule in plain words." } },
    { element: "[data-tour='review-approve']", popover: { title: "Approve", description: "Writes the contract's files and records their SHA-256 hashes. A run refuses a contract whose files changed after the approval." } },
  ], REVIEW_SEEN)
}

const REVIEW_SEEN = "amigo.tour.review.seen"

export function reviewTourSeen() {
  try {
    return localStorage.getItem(REVIEW_SEEN) === "1"
  } catch {
    return false
  }
}

function drive(steps: DriveStep[], seenKey: string) {
  const present = steps.filter((s) => !s.element || document.querySelector(s.element as string))
  const d = driver({
    steps: present, showProgress: true, progressText: "{{current}} of {{total}}", nextBtnText: "Next", prevBtnText: "Back", doneBtnText: "Done",
    popoverClass: "amigo-tour", smoothScroll: true, allowClose: true,
    onDestroyed: () => { try { localStorage.setItem(seenKey, "1") } catch { /* storage unavailable */ } },
  })
  d.drive()
}

export function tourSeen() {
  try {
    return localStorage.getItem(SEEN) === "1"
  } catch {
    return false
  }
}
