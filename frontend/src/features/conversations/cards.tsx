import { useId, useState, type ReactNode } from 'react'
import { CircleHelp, Info } from 'lucide-react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { DateOnly, DateTime } from '@/components/date-time'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { symptomName, symptomValue } from '@/features/complaints/words'
import { NotFixedAnswerDialog } from '@/features/customer/dialogs'
import { complaintPath } from '@/features/customer/paths'
import { STATUS } from '@/features/customer/words'
import { AnswerDialog } from '@/features/questions/answer-dialog'
import { useAnswer, type Question } from '@/features/questions/use-answer'
import { jobPath } from '@/features/technician/paths'
import type { Schemas } from '@/lib/api/client'
import { messageOf } from '@/lib/api/errors'
import { cn } from '@/lib/utils'
import type { Card, QuestionCard, StatusCard } from './queries'
import { CANCELLATION, NO_ANSWER } from './words'

const TEXT = 'wrap-anywhere whitespace-pre-wrap'
const focusChat = () => document.getElementById('chat')?.focus()

interface ChatCardProps {
  card: Card
  at: string
  /** Only the newest one says what the status is now. The others say what has happened. */
  isNewest: boolean
}

/** The backend made it. What it shows is the state of now, not of when it was posted. */
export function ChatCard({ card, at, isNewest }: ChatCardProps) {
  return card.card_type === 'information_request' ? (
    <QuestionInChat card={card} at={at} />
  ) : (
    <StatusInChat card={card} at={at} isNewest={isNewest} />
  )
}

interface FrameProps {
  title: string
  at: string
  icon: typeof Info
  waits?: boolean
  children?: ReactNode
}

function Frame({ title, at, icon: Icon, waits = false, children }: FrameProps) {
  const id = useId()
  return (
    <div
      role="group"
      aria-labelledby={id}
      className={cn(
        'flex w-full flex-col items-start gap-2 rounded-lg px-4 py-3',
        // Amber is only for what waits for this person (Doc 10 §15).
        waits ? 'bg-attention text-attention-foreground' : 'border bg-card',
      )}
    >
      <p id={id} className="flex items-start gap-2 font-medium">
        <Icon aria-hidden className="mt-1 size-4 shrink-0" />
        {title}
      </p>
      {children}
      <p className={cn('text-xs', !waits && 'text-muted-foreground')}>
        <DateTime at={at} />
      </p>
    </div>
  )
}

function QuestionInChat({ card, at }: { card: QuestionCard; at: string }) {
  const { request, answer, title } = card
  const canAnswer = !!request?.allowed_actions.includes('answer')
  return (
    <Frame title={title} at={at} icon={CircleHelp} waits={canAnswer}>
      {request ? (
        <p className={TEXT}>{request.prompt}</p>
      ) : (
        <p>You cannot see this any more, because the job is not yours now.</p>
      )}
      {request && <AnswerButtons question={request} allowed={canAnswer} />}
      {answer && request && <Given answer={answer} question={request} />}
      {request && !answer && !canAnswer && (
        <p className="text-sm font-medium">{NO_ANSWER[request.status]}</p>
      )}
    </Frame>
  )
}

/**
 * The same answers as on the page of the complaint or the job. A dialog stays open when somebody
 * else was faster, so nothing that was typed is lost.
 */
function AnswerButtons({ question, allowed }: { question: Question; allowed: boolean }) {
  // As it was when the person opened it.
  const [open, setOpen] = useState<Question | null>(null)
  const close = () => setOpen(null)
  const { kind, work_order_id: jobId, due_at: due } = question
  const isItFixed = kind === 'resolution_confirmation'
  return (
    <>
      {allowed && isItFixed && <IsItFixed question={question} onNo={() => setOpen(question)} />}
      {allowed && isItFixed && due && (
        <p className="text-sm">
          If we don’t hear from you, we will close this on <DateOnly at={due} />.
        </p>
      )}
      {allowed && kind === 'report_correction' && jobId && (
        // There the whole report can be changed, so that a wrong entry can be removed too.
        <Button asChild>
          <Link to={jobPath(jobId)}>Go to the report</Link>
        </Button>
      )}
      {allowed && (kind === 'complaint_clarification' || kind === 'completion_details') && (
        <Button type="button" onClick={() => setOpen(question)}>
          {kind === 'completion_details' ? 'Add what is missing' : 'Answer'}
        </Button>
      )}
      {open && isItFixed && (
        <NotFixedAnswerDialog question={open} allowed={allowed} onClose={close} />
      )}
      {open && !isItFixed && (
        <AnswerDialog
          question={open}
          allowed={allowed}
          onClose={close}
          onDone={() => {
            toast.success(
              kind === 'completion_details'
                ? 'Your report was sent. Our team checks it.'
                : 'Thank you. Our team has your answer.',
            )
            close()
          }}
        />
      )}
    </>
  )
}

function IsItFixed({ question, onNo }: { question: Question; onNo: () => void }) {
  const answer = useAnswer()
  const confirm = () =>
    answer.mutate(
      { questionId: question.id, answers: { outcome: 'fixed' } },
      {
        onSuccess: () => {
          toast.success('Thank you. The complaint is completed.')
          // This button goes away.
          focusChat()
        },
        // As a toast: after a conflict this question may be gone.
        onError: (error) => void toast.error(messageOf(error)),
      },
    )
  return (
    <div className="flex w-full flex-col gap-2 sm:w-auto sm:flex-row">
      <Button type="button" disabled={answer.isPending} onClick={confirm}>
        {answer.isPending ? 'Sending…' : 'Yes, it’s fixed'}
      </Button>
      <Button type="button" variant="outline" disabled={answer.isPending} onClick={onNo}>
        No, still a problem
      </Button>
    </div>
  )
}

function Given({ answer, question }: { answer: Schemas['CardAnswer']; question: Question }) {
  const isChoice = (key: string) =>
    question.fields.some((field) => field.key === key && field.type === 'choice')
  return (
    <div className="flex w-full flex-col gap-1 border-t pt-2">
      <p className="text-sm font-medium">
        Answered by {answer.answered_by}, <DateTime at={answer.answered_at} />
      </p>
      <dl className="flex flex-col gap-1">
        {answer.lines.map(({ key, label, value }) => (
          <div key={key}>
            <dt className="text-sm text-muted-foreground">{label}</dt>
            <dd className={TEXT}>
              {isChoice(key) ? symptomName(String(value)) : symptomValue(value)}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  )
}

interface StatusInChatProps {
  card: StatusCard
  at: string
  isNewest: boolean
}

function StatusInChat({ card, at, isNewest }: StatusInChatProps) {
  const { title, summary, reply, reopen_deadline: deadline, entity } = card
  const isRequest = entity.type === 'approval_request'
  return (
    <Frame title={title} at={at} icon={Info}>
      {isRequest && (
        <p>{CANCELLATION[card.status as Schemas['ApprovalStatus']] ?? CANCELLATION.cancelled}</p>
      )}
      {summary && (
        <p className={TEXT}>
          {isRequest ? 'Reason' : 'Why'}: {summary}
        </p>
      )}
      {reply && <p className={TEXT}>Answer: {reply}</p>}
      {deadline && (
        <p>
          Is it still a problem? You can reopen it until <DateTime at={deadline} />.
        </p>
      )}
      {!isRequest && (isNewest || deadline) && (
        <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
          {isNewest && (
            <span className="flex items-center gap-2">
              Now:
              <StatusNow status={card.status as Schemas['ComplaintStatus']} />
            </span>
          )}
          <Link
            to={complaintPath(entity.id)}
            className="inline-flex min-h-6 items-center rounded-sm underline outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
          >
            Open the complaint
          </Link>
        </p>
      )}
    </Frame>
  )
}

function StatusNow({ status }: { status: Schemas['ComplaintStatus'] }) {
  const { label, tone } = STATUS[status]
  // What waits for the person is the card of the question, and only that is amber.
  return <StatusBadge label={label} tone={tone === 'attention' ? 'neutral' : tone} />
}
