import { Ban, CircleCheck, CircleHelp, CircleX } from 'lucide-react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { DateTime } from '@/components/date-time'
import { Button } from '@/components/ui/button'
import { complaintPath, reviewPath } from '@/features/admin/paths'
import type { Schemas } from '@/lib/api/client'
import { messageOf, type ApiError } from '@/lib/api/errors'
import { Frame } from './card-frame'
import { focusChat, TEXT } from './card-helpers'
import { useConfirmAction, useRefuseAction, type Prepared } from './queries'
import {
  DECISION_BUTTON,
  DECISION_DID,
  DECISION_WILL,
  decisionKey,
  ENDED,
  REFUSE,
  REFUSED,
  type DecisionEffect,
} from './words'

const ICONS = {
  open: CircleHelp,
  done: CircleCheck,
  refused: Ban,
  ended: Ban,
  failed: CircleX,
} as const

/** The comment is the admin's own words, and it is shown whole. */
const SAVED: Record<Prepared['state'], string> = {
  open: 'This will be saved with the decision:',
  done: 'This was saved with the decision:',
  refused: 'This was not saved:',
  ended: 'This was not saved:',
  failed: 'This was not saved:',
}

const NOTHING = 'Nothing was decided by this card.'

const FAILED: Record<string, string> = {
  REVIEW_NOT_PENDING: `This was decided already, on the page of the review or in another chat. ${NOTHING}`,
  COMPLAINT_STATE_CONFLICT: `This did not work, because the complaint has changed. ${NOTHING}`,
  REPORT_NOT_FIXED: `The technician reports that the problem is not fixed, so the report cannot be accepted. ${NOTHING}`,
  PERMISSION_DENIED: `You may not make this decision. ${NOTHING}`,
}

type Review = Schemas['ReviewOnCardOut']

interface DecisionProps {
  title: string
  at: string
  chatId: string
  action: Prepared
  review: Review
}

/**
 * An admin's decision that the assistant has prepared. Only the click decides, with the same
 * checks as the page of the review. Nothing is shown as decided before the backend says so.
 */
export function DecisionInChat({ title, at, chatId, action, review }: DecisionProps) {
  const { state, lines } = action
  return (
    <Frame title={title} at={at} icon={ICONS[state]} waits={action.allowed_actions.length > 0}>
      <p className={state === 'open' ? undefined : 'font-medium'}>{stateText(action, review)}</p>
      {lines.length > 0 && (
        <div className="flex w-full flex-col gap-1 border-l-2 border-current/30 pl-3">
          <p className="text-sm font-medium">{SAVED[state]}</p>
          <dl className="flex flex-col gap-1">
            {lines.map(({ key, label, value }) => (
              <div key={key}>
                <dt className="text-sm">{label}</dt>
                <dd className={TEXT}>{String(value)}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}
      {state === 'open' && <Buttons action={action} review={review} chatId={chatId} />}
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        <Link to={reviewPath(review.id)} className={LINK}>
          Open the review
        </Link>
        {action.complaint_id && (
          <Link to={complaintPath(action.complaint_id)} className={LINK}>
            Open the complaint
          </Link>
        )}
      </div>
    </Frame>
  )
}

const LINK =
  'inline-flex min-h-6 items-center rounded-sm text-sm underline outline-none focus-visible:ring-3 focus-visible:ring-ring/50'

function stateText(action: Prepared, review: Review) {
  const { state, end_reason: reason, error_code: code } = action
  switch (state) {
    case 'open':
      return DECISION_WILL[decisionKey(review)]
    case 'done':
      return DECISION_DID[review.decision as DecisionEffect]
    case 'refused':
      return REFUSED.decide_review
    case 'ended':
      return ENDED[reason ?? 'not_possible']
    case 'failed':
      return (code && FAILED[code]) || `This did not work. ${NOTHING}`
  }
}

function problemText(error: ApiError) {
  if (error.code === 'STALE_VERSION') {
    return 'The review has changed, so nothing was decided. Read the card again, and press the button if you still want this.'
  }
  return messageOf(error)
}

function Buttons({ action, review, chatId }: { action: Prepared; review: Review; chatId: string }) {
  const confirm = useConfirmAction(chatId)
  const refuse = useRefuseAction(chatId)
  const { allowed_actions: allowed, version, id: actionId } = action
  const isPending = confirm.isPending || refuse.isPending
  const error = confirm.error ?? refuse.error
  const button = DECISION_BUTTON[decisionKey(review)]
  const now = (done: Prepared) => {
    const text = stateText(done, review)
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
          {refuse.isPending ? 'Sending…' : REFUSE.decide_review}
        </Button>
      </div>
      {error && (
        <p role="alert" className="text-sm font-medium">
          {problemText(error)}
        </p>
      )}
      <p className="text-sm">
        Only this button decides. A written “yes” decides nothing. You can do it until{' '}
        <DateTime at={action.expires_at} />.
      </p>
    </>
  )
}
