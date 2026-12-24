import { useState } from 'react'
import { Ban, CircleCheck, CircleHelp, CircleX } from 'lucide-react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { DateTime } from '@/components/date-time'
import { Button } from '@/components/ui/button'
import { AddFilesDialog } from '@/features/files/add-files-dialog'
import { jobPath } from '@/features/technician/paths'
import { BLOCKER_REASONS, OUTCOMES } from '@/features/work-orders/words'
import { messageOf, type ApiError } from '@/lib/api/errors'
import { Frame } from './card-frame'
import { focusChat, TEXT, type JobAction } from './card-helpers'
import { useConfirmAction, useRefuseAction, type Prepared } from './queries'
import { ENDED, JOB_BUTTON, JOB_DID, JOB_WILL, REFUSE, REFUSED, type JobEffect } from './words'

const ICONS = {
  open: CircleHelp,
  done: CircleCheck,
  refused: Ban,
  ended: Ban,
  failed: CircleX,
} as const

/** The technician checks every word before it is sent. */
const SENT: Record<Prepared['state'], string> = {
  open: 'This will be sent:',
  done: 'This was sent:',
  refused: 'This was not sent:',
  ended: 'This was not sent:',
  failed: 'This was not sent:',
}

const FAILED: Record<string, string> = {
  ALREADY_BLOCKED: 'Our team knows already that you cannot go on.',
  WORK_ORDER_STATE_CONFLICT: 'This did not work, because the job has changed.',
  INFORMATION_REQUEST_NOT_OPEN: 'This did not work, because the question was answered or closed.',
  PERMISSION_DENIED: 'You may not do this.',
}

interface JobActionProps {
  title: string
  at: string
  chatId: string
  action: JobAction
}

/**
 * What the assistant has prepared for a technician: a blocker, photos and files, an answer, or the
 * report. Only the click sends it, with the same checks as the page of the job.
 */
export function JobActionInChat({ title, at, chatId, action }: JobActionProps) {
  const { state, kind, question, lines, said, job } = action
  const canBeWrong = state === 'open' && (kind === 'submit_completion' || !!question)
  return (
    <Frame title={title} at={at} icon={ICONS[state]} waits={action.allowed_actions.length > 0}>
      <p className={state === 'open' ? undefined : 'font-medium'}>{stateText(action)}</p>
      {question && <p className={TEXT}>Our question: {question}</p>}
      {lines.length > 0 && (
        <div className="flex w-full flex-col gap-1 border-l-2 border-current/30 pl-3">
          <p className="text-sm font-medium">
            {kind === 'add_files' ? 'These were added:' : SENT[state]}
          </p>
          <dl className="flex flex-col gap-1">
            {lines.map(({ key, label, value }) => (
              <div key={key}>
                <dt className="text-sm">{label}</dt>
                <dd className={TEXT}>{valueText(key, value)}</dd>
                {key === 'outcome' && said && (
                  <dd className={`text-sm ${TEXT}`}>You wrote: “{said}”</dd>
                )}
              </div>
            ))}
          </dl>
        </div>
      )}
      {canBeWrong && (
        <p className="text-sm">
          Is something wrong or missing? Don’t send it. Tell the assistant, or change it on the page
          of the job.
        </p>
      )}
      {state === 'open' && <Buttons action={action} chatId={chatId} />}
      <Link
        to={jobPath(job.id)}
        className="inline-flex min-h-6 items-center rounded-sm text-sm underline outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        Open the job
      </Link>
    </Frame>
  )
}

function valueText(key: string, value: unknown) {
  const text = String(value)
  if (key === 'outcome') return OUTCOMES[text as keyof typeof OUTCOMES]?.label ?? text
  if (key === 'reason') return BLOCKER_REASONS[text as keyof typeof BLOCKER_REASONS] ?? text
  return text
}

const nothing = (kind: JobAction['kind']) =>
  kind === 'add_files' ? 'Nothing was added by this card.' : 'Nothing was sent by this card.'

function stateText({ state, effect, kind, end_reason: reason, error_code: code }: JobAction) {
  switch (state) {
    case 'open':
      return effect && JOB_WILL[effect as JobEffect]
    case 'done':
      return effect && JOB_DID[effect as JobEffect]
    case 'refused':
      return REFUSED[kind]
    case 'ended':
      return ENDED[reason ?? 'not_possible']
    case 'failed':
      return `${(code && FAILED[code]) || 'This did not work.'} ${nothing(kind)}`
  }
}

function problemText(error: ApiError) {
  if (error.code === 'STALE_VERSION') {
    return 'The job has changed, so nothing was sent. Read the card again, and press the button if you still want this.'
  }
  return messageOf(error)
}

function Buttons({ action, chatId }: { action: JobAction; chatId: string }) {
  const confirm = useConfirmAction(chatId)
  const refuse = useRefuseAction(chatId)
  const [isChoosing, setIsChoosing] = useState(false)
  const { allowed_actions: allowed, version, id: actionId, effect, kind, job } = action
  const isPending = confirm.isPending || refuse.isPending
  const error = confirm.error ?? refuse.error
  const now = (done: Prepared) => {
    const text = stateText({ ...done, kind, job })
    if (done.state === 'failed') toast.error(text)
    else if (done.state === 'done') toast.success(text)
    else toast(text)
    // The buttons go away.
    focusChat()
  }
  const send = () => {
    refuse.reset()
    confirm.mutate({ actionId, expected_version: version }, { onSuccess: now })
  }
  const canPress = allowed.length > 0 && !!effect
  return (
    <>
      {canPress && (
        <>
          <div className="flex w-full flex-col gap-2 sm:w-auto sm:flex-row">
            <Button
              type="button"
              disabled={isPending}
              className="h-auto min-h-11 py-1.5 whitespace-normal md:min-h-9"
              onClick={kind === 'add_files' ? () => setIsChoosing(true) : send}
            >
              {confirm.isPending ? 'Sending…' : JOB_BUTTON[effect as JobEffect]}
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
            Only this button sends something. A written “yes” sends nothing. You can do it until{' '}
            <DateTime at={action.expires_at} />.
          </p>
        </>
      )}
      {isChoosing && (
        <AddFilesDialog
          target={{ workOrderId: job.id }}
          title={`Photos and files for ${job.reference}`}
          description="Our team can see them. The customer cannot."
          allowed={canPress}
          onClose={(added) => {
            setIsChoosing(false)
            // The files are saved already. This only closes the card.
            if (added) send()
          }}
        />
      )}
    </>
  )
}
