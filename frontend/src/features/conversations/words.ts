import type { Role } from '@/features/identity/use-me'
import type { Schemas } from '@/lib/api/client'
import type { ToolCall } from './chats'

/** What the page is called in each area. */
export const PAGE_NAMES: Record<Role, string> = {
  customer: 'Conversations',
  admin: 'Assistant',
  technician: 'Assistant',
}

/** [while it works, done, not possible]. The names are those of Doc 09 §15. */
const TOOLS: Record<string, readonly [string, string, string]> = {
  get_complaint_status: forms('the complaint'),
  get_complaint_details: forms('the complaint'),
  get_my_complaints: forms('your complaints'),
  get_customer_assets: forms('your equipment'),
  get_open_information_requests: forms('our questions to you'),
  check_similar_complaints: forms('similar complaints'),
  create_complaint: card('to report the problem'),
  cancel_complaint: card('to cancel the complaint'),
  reopen_complaint: card('to open the complaint again'),
  submit_requested_information: card('to send your answer'),
  add_complaint_note: ['Saving your details…', 'Saved your details', 'Could not save your details'],
  get_work_order_details: forms('the job'),
  get_my_work_orders: forms('your jobs'),
  get_operational_summary: forms('the current numbers'),
  list_pending_approvals: forms('the decisions that wait'),
  get_complaint_statistics: forms('the numbers of complaints'),
  list_complaints: forms('complaints'),
  list_unassigned_complaints: forms('complaints without a technician'),
  list_overdue_complaints: forms('complaints that wait long'),
  list_blocked_complaints: forms('blocked complaints'),
  list_active_work_orders: forms('the jobs of the technicians'),
  list_technicians: forms('the technicians'),
  get_technician_availability: forms('who is working'),
  get_investigation_results: forms('the investigation'),
  get_technician_recommendations: forms('who can do the job'),
}

function forms(what: string) {
  return [`Looking up ${what}…`, `Looked up ${what}`, `Could not look up ${what}`] as const
}

/** These change nothing: they prepare a card, and the person decides. */
function card(what: string) {
  return [
    `Preparing a card ${what}…`,
    `Prepared a card ${what}`,
    `Could not prepare a card ${what}`,
  ] as const
}

/** A tool of a later version has no words here yet. */
const OTHER = ['Working on it…', 'One step was done', 'One step did not work'] as const

/** Everything else only looks something up. */
export const changesSomething = (tool: string) =>
  tool in TOOLS && !['get_', 'check_', 'list_'].some((start) => tool.startsWith(start))

export function toolText({ name, status }: Pick<ToolCall, 'name' | 'status'>) {
  const [working, done, failed] = TOOLS[name] ?? OTHER
  if (status === 'running') return working
  if (status === 'succeeded') return done
  return status === 'failed' ? failed : `${working.replace('…', '')}: stopped`
}

/** Of a question that nobody has answered, and that this person cannot answer. */
export const NO_ANSWER: Record<Schemas['InformationRequestStatus'], string> = {
  open: 'This waits for an answer.',
  answered: 'This was answered.',
  closed: 'This is done.',
  cancelled: 'This question was withdrawn. Nothing is left to do.',
  expired: 'This was closed without an answer.',
}

/** What became of the customer's request to cancel. */
export const CANCELLATION: Partial<Record<Schemas['ApprovalStatus'], string>> & {
  cancelled: string
} = {
  pending: 'Our team decides. The work goes on until then.',
  approved: 'Our team has accepted the request.',
  cancelled: 'The request was not carried out.',
}

type Effect = Schemas['ActionEffect']
type Kind = Schemas['ActionKind']

/** The assistant names these buttons too: backend/app/ai/tools/customer_words.py. */
export const CONFIRM: Record<Effect, string> = {
  cancelled: 'Yes, cancel it',
  cancellation_requested: 'Ask to cancel',
  reopened: 'Open it again',
  answered: 'Send answer',
  completed: 'Yes, it’s fixed',
  created: 'Send report',
}

/** The card also shows similar complaints. The click says that this is another problem. */
export const CONFIRM_DIFFERENT = 'It’s a different problem, send it'

export const REFUSE: Record<Kind, string> = {
  cancel_complaint: 'No, keep it',
  reopen_complaint: 'No, leave it',
  answer_question: 'Don’t send it',
  create_complaint: 'Don’t send it',
}

/** What a click does now. */
export const WILL: Record<Effect, string> = {
  cancelled: 'We will cancel the complaint at once and stop all work on it.',
  cancellation_requested:
    'Work has started already, so our team decides. The work goes on until then.',
  reopened: 'We will open the complaint again, and our team looks at it.',
  answered: 'Our team will get your answer.',
  completed: 'We will close the complaint as fixed.',
  created: 'Our team will get this report and look at it.',
}

/** What a click has done. */
export const DID: Record<Effect, string> = {
  cancelled: 'You confirmed this. The complaint is cancelled.',
  cancellation_requested: 'You confirmed this. We asked our team to cancel it, and they decide.',
  reopened: 'You confirmed this. The complaint was opened again.',
  answered: 'You confirmed this. Our team has your answer.',
  completed: 'You confirmed this. The complaint was closed as fixed.',
  created: 'You confirmed this. Our team has your report.',
}

export const REFUSED: Record<Kind, string> = {
  cancel_complaint: 'You said no. The complaint was not cancelled.',
  reopen_complaint: 'You said no. The complaint was not opened again.',
  answer_question: 'You said no. Nothing was sent.',
  create_complaint: 'You said no. Nothing was reported.',
}

export const ENDED: Record<Schemas['EndReason'], string> = {
  expired: 'This card has ended, because nobody confirmed it in time. Nothing was changed by it.',
  replaced: 'This card has ended, because a newer one took its place. Nothing was changed by it.',
  not_possible:
    'This is not possible any more, because something has changed. Nothing was changed by this card.',
}

/** Below an answer that is not complete. */
export function outcomeText(
  outcome: Schemas['RunOutcome'] | null,
  error: Schemas['RunError'] | null = null,
): string | null {
  switch (outcome) {
    case 'cancelled':
      return 'You stopped this answer.'
    case 'interrupted':
      return 'This answer was interrupted.'
    case 'failed':
      if (error === 'ANSWER_TOO_LONG') return 'This answer took too long.'
      if (error === 'ASSISTANT_UNAVAILABLE') {
        return 'The assistant is not available right now. Your message is saved.'
      }
      return 'This answer could not be finished.'
    default:
      return null
  }
}
