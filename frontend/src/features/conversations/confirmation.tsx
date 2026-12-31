import { useId, useState } from 'react'
import { Ban, CircleCheck, CircleHelp, CircleX } from 'lucide-react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { DateOnly, DateTime } from '@/components/date-time'
import { Choice, ChoiceField } from '@/components/forms/field'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { SEVERITIES, symptomName, symptomValue } from '@/features/complaints/words'
import { complaintPath } from '@/features/customer/paths'
import { MATCHES, STATUS } from '@/features/customer/words'
import { useSession } from '@/features/identity/session'
import { messageOf, type ApiError } from '@/lib/api/errors'
import { Frame } from './card-frame'
import { focusChat, isAdminAction, isJobAction, TEXT } from './card-helpers'
import { useConfirmAction, useRefuseAction, type ConfirmationCard, type Prepared } from './queries'
import { AdminActionInChat } from './decision'
import { JobActionInChat } from './job-action'
import {
  CONFIRM,
  CONFIRM_DIFFERENT,
  DID,
  ENDED,
  REFUSE,
  REFUSED,
  WILL,
  type CustomerEffect,
} from './words'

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
        <p>You cannot see this any more.</p>
      </Frame>
    )
  }
  if (isAdminAction(action)) {
    return <AdminActionInChat title={title} at={at} chatId={chatId} action={action} />
  }
  if (isJobAction(action)) {
    return <JobActionInChat title={title} at={at} chatId={chatId} action={action} />
  }
  const { state, question, lines } = action
  const isOpen = state === 'open'
  const isDangerous = lines.some(({ key, value }) => key === 'severity' && value === 'safety_risk')
  return (
    <Frame title={title} at={at} icon={ICONS[state]} waits={action.allowed_actions.length > 0}>
      <p className={isOpen ? undefined : 'font-medium'}>{stateText(action)}</p>
      {isOpen && isDangerous && (
        <p className="font-medium">
          Is anybody in danger? Move to safety first, and call the local emergency number.
        </p>
      )}
      {question && <p className={TEXT}>Our question: {question}</p>}
      <div className="flex w-full flex-col gap-1 border-l-2 border-current/30 pl-3">
        <p className="text-sm font-medium">{SAVED[state]}</p>
        <dl className="flex flex-col gap-1">
          {lines.map(({ key, label, value }) => (
            <div key={key}>
              <dt className="text-sm">{label}</dt>
              <dd className={TEXT}>{valueText(key, value)}</dd>
            </div>
          ))}
        </dl>
      </div>
      {isOpen ? (
        <>
          <SimilarOnes complaints={action.similar_complaints} />
          <Buttons action={action} chatId={chatId} />
        </>
      ) : (
        <Afterwards action={action} />
      )}
    </Frame>
  )
}

function valueText(key: string, value: unknown) {
  if (key === 'outcome') return symptomName(String(value))
  if (key === 'severity') return SEVERITIES[value as keyof typeof SEVERITIES] ?? String(value)
  return symptomValue(value)
}

const LINK =
  'inline-flex min-h-6 items-center rounded-sm text-sm underline outline-none focus-visible:ring-3 focus-visible:ring-ring/50'

/** Where it goes on. A problem that was not reported has no complaint. */
function Afterwards({ action }: { action: Prepared }) {
  const { state, kind, end_reason: reason } = action
  const { complaint_id: id, complaint_reference: reference, complaint_status: status } = action
  if (!id) {
    const canTryAgain = state === 'failed' || (state === 'ended' && reason !== 'replaced')
    return canTryAgain ? (
      <Link to="/customer/complaints/new" className={LINK}>
        Report a problem with the form
      </Link>
    ) : null
  }
  return (
    <>
      {kind === 'create_complaint' && status && (
        <p className="flex flex-wrap items-center gap-x-3 gap-y-1 font-medium">
          {reference} <StatusBadge {...STATUS[status]} />
        </p>
      )}
      <Link to={complaintPath(id)} className={LINK}>
        Open the complaint
      </Link>
      {kind === 'create_complaint' && (
        <p className="text-sm">You can add photos and files on its page.</p>
      )}
    </>
  )
}

/** The button below says that it is none of these. */
function SimilarOnes({ complaints }: { complaints: Prepared['similar_complaints'] }) {
  const id = useId()
  if (complaints.length === 0) return null
  return (
    <section aria-labelledby={id} className="flex w-full flex-col gap-2">
      <p id={id} className="font-medium">
        Is it one of these?
      </p>
      <ul className="flex flex-col gap-2">
        {complaints.map((one) => (
          <li
            key={one.complaint_id}
            className="rounded-2xl border bg-card p-3 text-card-foreground"
          >
            <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
              <Link to={complaintPath(one.complaint_id)} className={LINK}>
                {one.display_reference}
              </Link>
              <StatusBadge {...STATUS[one.status]} />
            </div>
            <p className="mt-1 line-clamp-3 wrap-anywhere">{one.description}</p>
            <p className="mt-1 text-sm text-muted-foreground">
              <DateOnly at={one.created_at} /> · {MATCHES[one.match_reason]}
            </p>
          </li>
        ))}
      </ul>
      <p className="text-sm">
        If it is, do not send this. Open the old complaint instead, or tell the assistant.
      </p>
    </section>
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
      return effect && WILL[effect as CustomerEffect]
    case 'done':
      return effect && DID[effect as CustomerEffect]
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
  if (error.code === 'POSSIBLE_DUPLICATE') {
    return 'We found a similar complaint, so nothing was sent yet. Look at it above, and press the button if this is a different problem.'
  }
  return messageOf(error)
}

function Buttons({ action, chatId }: { action: Prepared; chatId: string }) {
  const confirm = useConfirmAction(chatId)
  const refuse = useRefuseAction(chatId)
  const { me } = useSession()
  const [account, setAccount] = useState<string | null>(null)
  const [isAccountMissing, setIsAccountMissing] = useState(false)
  const choice = useId()
  const { effect, kind, allowed_actions: allowed, version, id: actionId } = action
  const { similar_complaints: similar, asks_for_account: asksForAccount } = action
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

  const press = () => {
    refuse.reset()
    if (asksForAccount && !account) {
      setIsAccountMissing(true)
      document.getElementsByName(choice)[0]?.focus()
      return
    }
    const click =
      kind === 'create_complaint'
        ? {
            seen_similar_complaint_ids: similar.map(({ complaint_id }) => complaint_id),
            ...(asksForAccount && { customer_account_id: account }),
          }
        : { expected_version: version }
    confirm.mutate({ actionId, ...click }, { onSuccess: now })
  }
  return (
    <>
      {asksForAccount && (
        <div className="w-full rounded-lg bg-card p-3 text-card-foreground">
          <ChoiceField
            label="Who is this for?"
            error={isAccountMissing ? 'Please choose one.' : undefined}
          >
            {me.customer_accounts.map(({ id, name }) => (
              <Choice
                key={id}
                name={choice}
                value={id}
                title={name}
                checked={account === id}
                disabled={isPending}
                onChange={() => {
                  setAccount(id)
                  setIsAccountMissing(false)
                }}
              />
            ))}
          </ChoiceField>
        </div>
      )}
      <div className="flex w-full flex-col gap-2 sm:w-auto sm:flex-row">
        <Button
          type="button"
          disabled={isPending}
          // The longest name needs two lines on a small phone.
          className="h-auto min-h-11 py-1.5 whitespace-normal md:min-h-9"
          onClick={press}
        >
          {confirm.isPending
            ? 'Sending…'
            : similar.length > 0
              ? CONFIRM_DIFFERENT
              : CONFIRM[effect as CustomerEffect]}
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
