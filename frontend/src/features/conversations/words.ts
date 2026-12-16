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
      return error === 'ANSWER_TOO_LONG'
        ? 'This answer took too long.'
        : 'This answer could not be finished.'
    default:
      return null
  }
}
