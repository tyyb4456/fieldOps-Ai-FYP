import type { Prepared } from './queries'

/** What somebody wrote, with its line breaks. */
export const TEXT = 'wrap-anywhere whitespace-pre-wrap'

/** After a button that goes away. */
export const focusChat = () => document.getElementById('chat')?.focus()

/** What the assistant prepares only for admins (ADR 0012). */
export type AdminAction = Prepared & {
  kind: 'decide_review' | 'release_assignment' | 'change_complaint'
}

/** What the assistant prepares for a technician is always about one of their jobs (ADR 0013). */
export type JobAction = Prepared & {
  kind: 'report_blocker' | 'add_files' | 'submit_completion' | 'answer_question'
  job: NonNullable<Prepared['job']>
}

/** The answer of a customer has no job. */
export const isJobAction = (action: Prepared): action is JobAction =>
  !!action.job &&
  ['report_blocker', 'add_files', 'submit_completion', 'answer_question'].includes(action.kind)

export const isAdminAction = (action: Prepared): action is AdminAction =>
  ['decide_review', 'release_assignment', 'change_complaint'].includes(action.kind)
