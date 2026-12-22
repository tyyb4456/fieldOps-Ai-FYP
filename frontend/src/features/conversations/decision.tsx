import { Ban, CircleCheck, CircleHelp, CircleX } from 'lucide-react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { DateTime } from '@/components/date-time'
import { Button } from '@/components/ui/button'
import { complaintPath, reviewPath } from '@/features/admin/paths'
import { whyNot } from '@/features/admin/words'
import { PRIORITIES, SEVERITIES } from '@/features/complaints/words'
import { WORK_STATUS } from '@/features/work-orders/words'
import { messageOf, type ApiError } from '@/lib/api/errors'
import { Frame } from './card-frame'
import { focusChat, TEXT, type AdminAction } from './card-helpers'
import { useConfirmAction, useRefuseAction, type Prepared } from './queries'
import {
  DECISION_BUTTON,
  DECISION_DID,
  DECISION_WILL,
  decisionKey,
  ENDED,
  REFUSE,
  REFUSED,
  STEP_BUTTON,
  STEP_DID,
  STEP_WILL,
  type DecisionEffect,
  type StepEffect,
} from './words'

const ICONS = {
  open: CircleHelp,
  done: CircleCheck,
  refused: Ban,
  ended: Ban,
  failed: CircleX,
} as const

/** The comment or the reason is the admin's own words, and it is shown whole. */
const SAVED: Record<Prepared['state'], string> = {
  open: 'This will be saved with the decision:',
  done: 'This was saved with the decision:',
  refused: 'This was not saved:',
  ended: 'This was not saved:',
  failed: 'This was not saved:',
}

type Kind = AdminAction['kind']

const NOTHING: Record<Kind, string> = {
  decide_review: 'Nothing was decided by this card.',
  release_assignment: 'Nobody was released by this card.',
  change_complaint: 'Nothing was changed by this card.',
}

const FAILED: Record<string, string> = {
  REVIEW_NOT_PENDING: 'This was decided already, on the page of the review or in another chat.',
  COMPLAINT_STATE_CONFLICT: 'This did not work, because the complaint has changed.',
  WORK_ORDER_STATE_CONFLICT:
    'This did not work, because the technician does not have this job any more, or because the job has changed.',
  TECHNICIAN_NOT_ELIGIBLE: 'This did not work, because the technician could not take the job.',
  MANUAL_SELECTION_REQUIRED:
    'All technicians were rejected 3 times already, so you have to choose one now.',
  REPORT_NOT_FIXED:
    'The technician reports that the problem is not fixed, so the report cannot be accepted.',
  PERMISSION_DENIED: 'You may not do this.',
}

/** What the click changes, for the text about an old version. */
const SUBJECT: Record<Kind, string> = {
  decide_review: 'The review has changed, so nothing was decided.',
  release_assignment: 'The job has changed, so nobody was released.',
  change_complaint: 'The complaint has changed, so nothing was done.',
}

interface AdminActionProps {
  title: string
  at: string
  chatId: string
  action: AdminAction
}

/**
 * What the assistant has prepared for an admin: a decision, the release of a technician, or a
 * change of a complaint. Only the click does it, with the same checks as the pages. Nothing is
 * shown as done before the backend says so.
 */
export function AdminActionInChat({ title, at, chatId, action }: AdminActionProps) {
  const { state, lines, technician, job, not_eligible: notEligible, changes, review } = action
  return (
    <Frame title={title} at={at} icon={ICONS[state]} waits={action.allowed_actions.length > 0}>
      {(technician || job) && (
        <dl className="flex flex-col gap-1">
          {technician && <Fact label="Technician" value={technician.name} />}
          {job && (
            <Fact label="Job" value={`${job.reference} (${WORK_STATUS[job.status].label})`} />
          )}
        </dl>
      )}
      {changes.length > 0 && (
        <dl className="flex flex-col gap-1">
          {changes.map(({ field, old, new: value }) => (
            <Fact
              key={field}
              label={FIELDS[field]}
              value={`${valueText(field, value)} (before: ${valueText(field, old)})`}
            />
          ))}
        </dl>
      )}
      <p className={state === 'open' ? undefined : 'font-medium'}>{stateText(action)}</p>
      {notEligible && (
        <ul className="list-disc pl-5">
          {whyNot(notEligible).map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      )}
      {lines.length > 0 && (
        <div className="flex w-full flex-col gap-1 border-l-2 border-current/30 pl-3">
          <p className="text-sm font-medium">{SAVED[state]}</p>
          <dl className="flex flex-col gap-1">
            {lines.map(({ key, label, value }) => (
              <Fact key={key} label={label} value={String(value)} />
            ))}
          </dl>
        </div>
      )}
      {state === 'open' && <Buttons action={action} chatId={chatId} />}
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        {review && (
          <Link to={reviewPath(review.id)} className={LINK}>
            Open the review
          </Link>
        )}
        {action.complaint_id && (
          <Link to={complaintPath(action.complaint_id)} className={LINK}>
            Open the complaint
          </Link>
        )}
      </div>
    </Frame>
  )
}

const Fact = ({ label, value }: { label: string; value: string }) => (
  <div>
    <dt className="text-sm">{label}</dt>
    <dd className={TEXT}>{value}</dd>
  </div>
)

type Field = Prepared['changes'][number]['field']

const FIELDS: Record<Field, string> = {
  priority: 'Priority',
  severity: 'How bad is it?',
  asset: 'Equipment',
}

function valueText(field: Field, value: string | null) {
  if (value === null) return 'not known'
  if (field === 'priority') return PRIORITIES[value as keyof typeof PRIORITIES]?.label ?? value
  if (field === 'severity') return SEVERITIES[value as keyof typeof SEVERITIES] ?? value
  return value
}

const LINK =
  'inline-flex min-h-6 items-center rounded-sm text-sm underline outline-none focus-visible:ring-3 focus-visible:ring-ring/50'

const STEP: Record<Exclude<Kind, 'decide_review'>, StepEffect> = {
  release_assignment: 'released',
  change_complaint: 'changed',
}

/** The words of a card: a decision has its own for each review. */
function wordsOf({ kind, review, technician }: AdminAction) {
  if (kind !== 'decide_review') {
    const step = STEP[kind]
    return { button: STEP_BUTTON[step], will: STEP_WILL[step], did: STEP_DID[step] }
  }
  if (!review) return {}
  const key = decisionKey(review)
  const did = technician
    ? `You confirmed this. ${technician.name} has the job.`
    : DECISION_DID[review.decision as DecisionEffect]
  return { button: DECISION_BUTTON[key], will: DECISION_WILL[key], did }
}

function stateText(action: AdminAction) {
  const { kind, state, end_reason: reason, error_code: code } = action
  switch (state) {
    case 'open':
      return wordsOf(action).will
    case 'done':
      return wordsOf(action).did
    case 'refused':
      return REFUSED[kind]
    case 'ended':
      return ENDED[reason ?? 'not_possible']
    case 'failed':
      return `${(code && FAILED[code]) || 'This did not work.'} ${NOTHING[kind]}`
  }
}

function problemText(error: ApiError, kind: Kind) {
  if (error.code === 'STALE_VERSION') {
    return `${SUBJECT[kind]} Read the card again, and press the button if you still want this.`
  }
  return messageOf(error)
}

function Buttons({ action, chatId }: { action: AdminAction; chatId: string }) {
  const confirm = useConfirmAction(chatId)
  const refuse = useRefuseAction(chatId)
  const { allowed_actions: allowed, version, id: actionId } = action
  const isPending = confirm.isPending || refuse.isPending
  const error = confirm.error ?? refuse.error
  const { button } = wordsOf(action)
  const now = (done: Prepared) => {
    const text = stateText({ ...done, kind: action.kind })
    if (done.state === 'failed') toast.error(text)
    else if (done.state === 'done') toast.success(text)
    else toast(text)
    // The buttons go away.
    focusChat()
  }
  if (allowed.length === 0 || !button) return null
  return (
    <>
      <div className="flex w-full flex-col gap-2 sm:w-auto sm:flex-row">
        <Button
          type="button"
          disabled={isPending}
          className="h-auto min-h-11 py-1.5 whitespace-normal md:min-h-9"
          onClick={() => {
            refuse.reset()
            confirm.mutate({ actionId, expected_version: version }, { onSuccess: now })
          }}
        >
          {confirm.isPending ? 'Sending…' : button}
        </Button>
        <Button
          type="button"
          variant="outline"
          disabled={isPending}
          onClick={() => {
            confirm.reset()
            refuse.mutate(actionId, { onSuccess: now })
          }}
        >
          {refuse.isPending ? 'Sending…' : REFUSE[action.kind]}
        </Button>
      </div>
      {error && (
        <p role="alert" className="text-sm font-medium">
          {problemText(error, action.kind)}
        </p>
      )}
      <p className="text-sm">
        Only this button decides. A written “yes” decides nothing. You can do it until{' '}
        <DateTime at={action.expires_at} />.
      </p>
    </>
  )
}
