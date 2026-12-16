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
  get_work_order_details: forms('the job'),
  get_my_work_orders: forms('your jobs'),
  get_operational_summary: forms('the current numbers'),
}

function forms(what: string) {
  return [`Looking up ${what}…`, `Looked up ${what}`, `Could not look up ${what}`] as const
}

/** A tool of a later version has no words here yet. */
const OTHER = ['Working on it…', 'One step was done', 'One step did not work'] as const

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
