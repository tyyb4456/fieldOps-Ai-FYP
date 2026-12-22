import type { Prepared } from './queries'

/** What somebody wrote, with its line breaks. */
export const TEXT = 'wrap-anywhere whitespace-pre-wrap'

/** After a button that goes away. */
export const focusChat = () => document.getElementById('chat')?.focus()

/** What the assistant prepares only for admins (ADR 0012). */
export type AdminAction = Prepared & {
  kind: 'decide_review' | 'release_assignment' | 'change_complaint'
}

export const isAdminAction = (action: Prepared): action is AdminAction =>
  ['decide_review', 'release_assignment', 'change_complaint'].includes(action.kind)
