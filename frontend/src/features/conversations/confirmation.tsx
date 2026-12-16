import { Ban, CircleCheck, CircleHelp, CircleX } from 'lucide-react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { DateTime } from '@/components/date-time'
import { Button } from '@/components/ui/button'
import { symptomName, symptomValue } from '@/features/complaints/words'
import { complaintPath } from '@/features/customer/paths'
import { messageOf, type ApiError } from '@/lib/api/errors'
import { Frame } from './card-frame'
import { focusChat, TEXT } from './card-helpers'
import { useConfirmAction, useRefuseAction, type ConfirmationCard, type Prepared } from './queries'
import { CONFIRM, DID, ENDED, REFUSE, REFUSED, WILL } from './words'

const ICONS = {
  open: CircleHelp,
  done: CircleCheck,
  refused: Ban,
  ended: Ban,
  failed: CircleX,
} as const

/** What will be saved with the click must be readable word for word. */
const SAVED: Record<Prepared['state'], string> = {
  open: 'This will be saved:',
  done: 'This was saved:',
  refused: 'This was not saved:',
  ended: 'This was not saved:',
  failed: 'This was not saved:',
}

interface ConfirmationProps {
  card: ConfirmationCard
  at: string
  chatId: string
}

/**
 * Something that the assistant has prepared. Only a click does it, and the backend says what
 * happened. Nothing is shown as done before that.
 */
export function ConfirmationInChat({ card, at, chatId }: ConfirmationProps) {
  const { action, title } = card
  if (!action) {
    return (
      <Frame title={title} at={at} icon={Ban}>
        <p>You cannot see this complaint any more.</p>
      </Frame>
    )
  }
  const { state, question, lines, complaint_id: complaintId } = action
  const isOpen = state === 'open'
  return (
    <Frame title={title} at={at} icon={ICONS[state]} waits={action.allowed_actions.length > 0}>
      <p className={isOpen ? undefined : 'font-medium'}>{stateText(action)}</p>
      {question && <p className={TEXT}>Our question: {question}</p>}
      <div className="flex w-full flex-col gap-1 border-l-2 border-current/30 pl-3">
        <p className="text-sm font-medium">{SAVED[state]}</p>
        <dl className="flex flex-col gap-1">
          {lines.map(({ key, label, value }) => (
            <div key={key}>
              <dt className="text-sm">{label}</dt>
              <dd className={TEXT}>
                {key === 'outcome' ? symptomName(String(value)) : symptomValue(value)}
              </dd>
            </div>
          ))}
        </dl>
      </div>
      {isOpen ? (
        <Buttons action={action} chatId={chatId} />
      ) : (
        <Link
          to={complaintPath(complaintId)}
          className="inline-flex min-h-6 items-center rounded-sm text-sm underline outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
        >
          Open the complaint
        </Link>
      )}
    </Frame>
  )
}

const CHANGED =
  'This did not work, because the complaint has changed. Nothing was changed by this card.'

const FAILED: Record<string, string> = {
  COMPLAINT_STATE_CONFLICT: CHANGED,
  INFORMATION_REQUEST_NOT_OPEN: CHANGED,
  CANCELLATION_ALREADY_REQUESTED: CHANGED,
  REOPEN_WINDOW_CLOSED:
    'This did not work, because it is too late to open it again. Nothing was changed by this card.',
}

function stateText({ state, effect, end_reason: reason, kind, error_code: code }: Prepared) {
  switch (state) {
    case 'open':
      return effect && WILL[effect]
    case 'done':
      return effect && DID[effect]
    case 'refused':
      return REFUSED[kind]
    case 'ended':
      return ENDED[reason ?? 'not_possible']
    case 'failed':
      return (code && FAILED[code]) || 'This did not work. Nothing was changed by this card.'
  }
}

function problemText(error: ApiError) {
  // The card shows the new state already, also what a click does now.
  if (error.code === 'STALE_VERSION') {
    return 'The complaint has changed, so nothing was done yet. Read the card again, and press the button if you still want this.'
  }
  return messageOf(error)
}

function Buttons({ action, chatId }: { action: Prepared; chatId: string }) {
  const confirm = useConfirmAction(chatId)
  const refuse = useRefuseAction(chatId)
  const { effect, kind, allowed_actions: allowed, version, id: actionId } = action
  const isPending = confirm.isPending || refuse.isPending
  const error = confirm.error ?? refuse.error
  const now = (done: Prepared) => {
    const text = stateText(done)
    if (done.state === 'failed') toast.error(text)
    else if (done.state === 'done') toast.success(text)
    else toast(text)
    // The buttons go away.
    focusChat()
  }
  if (allowed.length === 0 || !effect) return null
  return (
    <>
      <div className="flex w-full flex-col gap-2 sm:w-auto sm:flex-row">
        <Button
          type="button"
          disabled={isPending}
          onClick={() => {
            refuse.reset()
            confirm.mutate({ actionId, version }, { onSuccess: now })
          }}
        >
          {confirm.isPending ? 'Sending…' : CONFIRM[effect]}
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
          {refuse.isPending ? 'Sending…' : REFUSE[kind]}
        </Button>
      </div>
      {error && (
        <p role="alert" className="text-sm font-medium">
          {problemText(error)}
        </p>
      )}
      <p className="text-sm">
        Nothing happens until you decide. You can do it until <DateTime at={action.expires_at} />.
      </p>
    </>
  )
}
