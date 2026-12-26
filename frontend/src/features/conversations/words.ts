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
  get_my_schedule: forms('your schedule'),
  search_customer_knowledge: [
    'Looking in the manuals…',
    'Looked in the manuals',
    'Could not look in the manuals',
  ],
  search_technical_knowledge: [
    'Looking for technical knowledge…',
    'Looked for technical knowledge',
    'Could not look for technical knowledge',
  ],
  record_technician_observation: ['Writing it down…', 'Wrote it down', 'Could not write it down'],
  record_parts_used: [
    'Writing down the parts…',
    'Wrote down the parts',
    'Could not write down the parts',
  ],
  report_blocker: card('to say that you cannot go on'),
  attach_evidence: card('for photos and files'),
  submit_completion_details: card('to send the report'),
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
  list_customer_equipment: forms('the customer’s equipment'),
  record_review_decision: card('for your decision'),
  record_assignment_decision: card('for your choice of a technician'),
  release_technician: card('to release the technician'),
  change_complaint: card('to change the complaint'),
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
  tool in TOOLS && !['get_', 'check_', 'list_', 'search_'].some((start) => tool.startsWith(start))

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
/** What an admin's decision does. Its words are below, with the review. */
export type DecisionEffect = Extract<Effect, 'approved' | 'rejected' | 'changes_requested'>
/** What else only an admin does: release a technician, or change a complaint. */
export type StepEffect = Extract<Effect, 'released' | 'changed'>
/** What only a technician sends about a job. Their answer is `answered`, as a customer's. */
type JobOnlyEffect = Extract<Effect, 'blocker_reported' | 'files_added' | 'report_sent'>
export type JobEffect = JobOnlyEffect | 'answered'
export type CustomerEffect = Exclude<Effect, DecisionEffect | StepEffect | JobOnlyEffect>

/** The assistant names these buttons too: backend/app/ai/tools/customer_words.py. */
export const CONFIRM: Record<CustomerEffect, string> = {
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
  decide_review: 'Not now',
  release_assignment: 'Not now',
  change_complaint: 'Not now',
  report_blocker: 'Don’t send it',
  add_files: 'Not now',
  submit_completion: 'Don’t send it',
}

/** What a click does now. */
export const WILL: Record<CustomerEffect, string> = {
  cancelled: 'We will cancel the complaint at once and stop all work on it.',
  cancellation_requested:
    'Work has started already, so our team decides. The work goes on until then.',
  reopened: 'We will open the complaint again, and our team looks at it.',
  answered: 'Our team will get your answer.',
  completed: 'We will close the complaint as fixed.',
  created: 'Our team will get this report and look at it.',
}

/** What a click has done. */
export const DID: Record<CustomerEffect, string> = {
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
  decide_review: 'You said no. Nothing was decided.',
  release_assignment: 'You said no. The technician still has the job.',
  change_complaint: 'You said no. The complaint was not changed.',
  report_blocker: 'You said no. Our team was not told.',
  add_files: 'You said no. Nothing was added.',
  submit_completion: 'You said no. The report was not sent.',
}

export const ENDED: Record<Schemas['EndReason'], string> = {
  expired: 'This card has ended, because nobody confirmed it in time. Nothing was changed by it.',
  replaced: 'This card has ended, because a newer one took its place. Nothing was changed by it.',
  not_possible:
    'This is not possible any more, because something has changed. Nothing was changed by this card.',
  decided_elsewhere:
    'This card has ended, because the review was decided on its page or in another chat. Nothing was changed by it.',
  released_elsewhere:
    'This card has ended, because the technician was released on the page of the job or in another chat. Nothing was changed by it.',
  technician_not_eligible:
    'This is not possible now, because the technician cannot take the job. Nobody was assigned by this card.',
  already_blocked:
    'This card has ended, because our team knows already that you cannot go on. Nothing was sent by it.',
  reported_elsewhere:
    'This card has ended, because the report was sent on the page of the job or in another chat. Nothing was sent by it.',
  job_changed:
    'This card has ended, because something was written down on the job since. Nothing was sent by it. Ask the assistant for a new card, and it has everything.',
}

/** A technician's cards. The assistant names these buttons too: technician_words.py. */
export const JOB_BUTTON: Record<JobEffect, string> = {
  blocker_reported: 'Tell our team',
  files_added: 'Add photos and files',
  answered: 'Send answer',
  report_sent: 'Send report',
}

export const JOB_WILL: Record<JobEffect, string> = {
  blocker_reported: 'Our team will see that you cannot go on, and why. You keep the job.',
  files_added: 'You choose the photos and files. Our team can see them. The customer cannot.',
  answered: 'Our team will get your answer in a new version of the report, and check it.',
  report_sent: 'Our team will get this report and check it.',
}

export const JOB_DID: Record<JobEffect, string> = {
  blocker_reported: 'You confirmed this. Our team sees now that you cannot go on.',
  files_added: 'You added photos or files to the job.',
  answered: 'You confirmed this. Our team has your answer and checks the report.',
  report_sent: 'You confirmed this. Your report was sent, and our team checks it.',
}

/** An admin's decision, by the review (its type, or `reopen`) and the decision. */
export type DecisionKey = `${Schemas['ApprovalType'] | 'reopen'}:${DecisionEffect}`

export function decisionKey({ type, kind, decision }: Schemas['ReviewOnCardOut']): DecisionKey {
  return `${kind === 'reopen' ? 'reopen' : type}:${decision as DecisionEffect}`
}

/** The assistant names these buttons too: backend/app/ai/tools/admin_words.py. */
export const DECISION_BUTTON: Partial<Record<DecisionKey, string>> = {
  'complaint_review:approved': 'Approve',
  'complaint_review:rejected': 'Reject',
  'complaint_review:changes_requested': 'Ask the customer',
  'reopen:approved': 'Approve reopening',
  'reopen:rejected': 'Reject reopening',
  'reopen:changes_requested': 'Ask the customer',
  'assignment_review:approved': 'Assign technician',
  'assignment_review:rejected': 'Reject all technicians',
  'report_review:approved': 'Accept report',
  'report_review:changes_requested': 'Send back to technician',
  'cancellation_request:approved': 'Cancel the complaint',
  'cancellation_request:rejected': 'Refuse to cancel',
}

/** What the click does, the same as on the page of the review. */
export const DECISION_WILL: Partial<Record<DecisionKey, string>> = {
  'complaint_review:approved': 'The complaint is approved, and the work is prepared.',
  'complaint_review:rejected': 'The complaint is rejected. The customer reads the reason.',
  'complaint_review:changes_requested':
    'The customer gets the question, and the complaint waits for their answer.',
  'reopen:approved': 'The complaint is open again, and new work is prepared.',
  'reopen:rejected': 'The complaint stays completed. The customer reads the reason.',
  'reopen:changes_requested':
    'The customer gets the question, and the complaint waits for their answer.',
  'assignment_review:approved': 'The technician gets the job. The rules are checked again first.',
  'assignment_review:rejected':
    'Nobody gets the job. The technicians are ranked again, and a new review waits for you.',
  'report_review:approved':
    'The report is accepted, and the job is finished. The customer reads the work and the parts. To show more or less, decide on the page of the review.',
  'report_review:changes_requested':
    'The technician gets the question and corrects the report. The customer does not see it.',
  'cancellation_request:approved': 'The complaint is cancelled, and all work on it stops.',
  'cancellation_request:rejected': 'The work goes on. The customer reads the reason.',
}

export const DECISION_DID: Record<DecisionEffect, string> = {
  approved: 'You confirmed this. The approval is recorded, as on the page of the review.',
  rejected: 'You confirmed this. The rejection is recorded, as on the page of the review.',
  changes_requested: 'You confirmed this. The question was sent, as on the page of the review.',
}

/** Releasing and changing. The assistant names these buttons too: admin_words.py. */
export const STEP_BUTTON: Record<StepEffect, string> = {
  released: 'Release technician',
  changed: 'Save the change',
}

export const STEP_WILL: Record<StepEffect, string> = {
  released:
    'The technician loses the job, and what was done so far stays. After that you choose who gets it.',
  changed: 'Only this is changed. Nothing else changes with it.',
}

export const STEP_DID: Record<StepEffect, string> = {
  released:
    'You confirmed this. The technician no longer has the job. A new review follows, where you choose who gets it.',
  changed: 'You confirmed this. The complaint was changed.',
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
