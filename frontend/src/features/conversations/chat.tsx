import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowLeft } from 'lucide-react'
import { Link, Navigate, useLocation } from 'react-router'
import { toast } from 'sonner'
import { ErrorState, LoadingState, QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { complaintPath as adminComplaintPath } from '@/features/admin/paths'
import { complaintPath as customerComplaintPath } from '@/features/customer/paths'
import type { Role } from '@/features/identity/use-me'
import { jobPath } from '@/features/technician/paths'
import { useApi } from '@/lib/api/api-context'
import { messageOf } from '@/lib/api/errors'
import { isActive, isBusy, type Answer } from './chats'
import { useChats, useChatState } from './chats-context'
import { Composer, UnsentText } from './composer'
import { Messages } from './messages'
import { conversationPath, conversationsPath } from './paths'
import { PinnedCards } from './pinned'
import {
  loadNewer,
  useConversation,
  useMessages,
  useStop,
  type Card,
  type Conversation,
  type Message,
} from './queries'
import { RenameDialog } from './rename-dialog'
import { outcomeText, PAGE_NAMES } from './words'

interface ChatProps {
  id: string
  area: Role
  /** The list is beside it, so this is not the main heading, and there is no way back. */
  isBeside: boolean
}

export function Chat({ id, area, isBeside }: ChatProps) {
  const query = useConversation(id)
  const { draft } = useChatState(id)
  const { data, error } = query
  const isRefused = error !== null && !error.isTemporary
  const conversation = isRefused ? undefined : data
  useNewest(id, conversation, query.dataUpdatedAt)

  if (conversation && conversation.area !== area) {
    // Somebody with several roles has opened a link in the wrong one.
    return <Navigate to={conversationPath(conversation.area, id)} replace />
  }
  const title = conversation?.title ?? 'Chat'
  return (
    <section
      id="chat"
      tabIndex={-1}
      aria-label={title}
      className="flex min-h-0 min-w-0 flex-1 flex-col outline-none"
    >
      <title>{`${title} – FieldOps AI`}</title>
      <Header title={title} area={area} conversation={conversation} isBeside={isBeside} />
      {conversation ? (
        <OpenChat conversation={conversation} />
      ) : (
        <div className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-4 overflow-y-auto p-4">
          {error ? (
            <ErrorState error={error} onRetry={() => void query.refetch()} />
          ) : (
            <LoadingState />
          )}
          {error && draft && <UnsentText text={draft} />}
        </div>
      )}
    </section>
  )
}

/** Follows what happens to this chat elsewhere: an answer being written, and new messages. */
function useNewest(id: string, conversation: Conversation | undefined, loadedAt: number) {
  const chats = useChats()
  const api = useApi()
  const queries = useQueryClient()
  const run = conversation?.newest_run
  useEffect(() => {
    // Also when nothing is new (`loadedAt`): the server can be reached again, so an answer whose
    // connection was lost is worth another try.
    if (run && loadedAt) chats.saw(id, run)
  }, [chats, id, run, loadedAt])

  const activity = conversation?.last_activity_at
  const seen = useRef(activity)
  useEffect(() => {
    if (activity === undefined || activity === seen.current) return
    // The messages were loaded together with the first one.
    const isFirst = seen.current === undefined
    seen.current = activity
    if (isFirst) return
    loadNewer(queries, api, id).catch(() => {
      // The next look at the conversation tries it again.
      seen.current = ''
    })
  }, [activity, loadedAt, queries, api, id])
}

interface HeaderProps extends Omit<ChatProps, 'id'> {
  title: string
  conversation: Conversation | undefined
}

function Header({ title, area, conversation, isBeside }: HeaderProps) {
  const [isRenaming, setIsRenaming] = useState(false)
  const { search } = useLocation()
  const Title = isBeside ? 'h2' : 'h1'
  return (
    <header className="border-b px-4 py-2">
      <div className="mx-auto flex min-h-11 max-w-3xl items-center gap-2">
        {!isBeside && (
          <Button asChild variant="ghost" size="icon" className="-ml-3 md:size-11">
            <Link
              to={{ pathname: conversationsPath(area), search }}
              aria-label={`Back to ${PAGE_NAMES[area]}`}
            >
              <ArrowLeft aria-hidden className="size-5" />
            </Link>
          </Button>
        )}
        <div className="min-w-0 flex-1">
          <Title className="truncate text-lg font-semibold" title={title}>
            {title}
          </Title>
          {conversation && <About conversation={conversation} />}
        </div>
        {conversation?.allowed_actions.includes('rename') && (
          <Button type="button" variant="outline" onClick={() => setIsRenaming(true)}>
            Rename
          </Button>
        )}
      </div>
      {isRenaming && conversation && (
        <RenameDialog conversation={conversation} onClose={() => setIsRenaming(false)} />
      )}
    </header>
  )
}

/** What the chat is about. Only a link when the person can open it. */
function About({ conversation }: { conversation: Conversation }) {
  const {
    area,
    allowed_actions,
    linked_complaint_id: complaintId,
    linked_complaint_reference: complaint,
    linked_work_order_id: jobId,
    linked_work_order_reference: job,
  } = conversation
  let to: string | null = null
  let name: string | null = null
  if (jobId && job) {
    name = `job ${job}`
    // Without any action, the technician has lost the job.
    if (area === 'technician' && allowed_actions.length > 0) to = jobPath(jobId)
  } else if (complaintId && complaint) {
    name = `complaint ${complaint}`
    if (area === 'admin') to = adminComplaintPath(complaintId)
    if (area === 'customer') to = customerComplaintPath(complaintId)
  }
  if (!name) return null
  return (
    <p className="truncate text-sm text-muted-foreground">
      {to ? (
        <Link
          to={to}
          className="inline-flex min-h-6 items-center rounded-sm underline outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
        >
          Open {name}
        </Link>
      ) : (
        `About ${name}`
      )}
    </p>
  )
}

function OpenChat({ conversation }: { conversation: Conversation }) {
  const { conversation_id: id, allowed_actions, newest_run: run } = conversation
  const chats = useChats()
  const { draft, answer, problem } = useChatState(id)
  const messages = useMessages(id)
  const stop = useStop(id)
  const log = useRef<HTMLElement>(null)
  const busy = isBusy(answer)
  const canSend = allowed_actions.includes('send_message')
  // While an answer is on its way, nobody can send. That does not make it read-only.
  const isReadOnly = !canSend && !busy && !isActive(run)
  const canStop = busy && run?.run_id === answer?.runId && run?.allowed_actions.includes('cancel')

  // The column is reversed, so its end is at 0.
  const showEnd = () => log.current?.scrollTo?.({ top: 0 })
  return (
    <>
      {conversation.area === 'admin' && <PinnedCards cards={conversation.pinned_cards} />}
      <div className="flex min-h-0 flex-1 flex-col">
        <QueryState
          query={messages}
          loading={
            <div className="mx-auto w-full max-w-3xl flex-1 p-4">
              <LoadingState />
            </div>
          }
        >
          {(items) => (
            <>
              <CardNews messages={items} />
              <Messages
                ref={log}
                chatId={id}
                messages={items}
                query={messages}
                answer={answer}
                newestRun={run}
                empty={isNewProblem(conversation) && <HowToReport />}
              >
                {run?.allowed_actions.includes('retry') && !busy && (
                  <Button
                    type="button"
                    variant="outline"
                    className="mr-auto"
                    onClick={() => {
                      showEnd()
                      // This button goes away.
                      document.getElementById('chat')?.focus()
                      chats.tryAgain(id, run.run_id)
                    }}
                  >
                    Try again
                  </Button>
                )}
                {run?.error_code === 'ASSISTANT_UNAVAILABLE' && !busy && (
                  <WithoutAssistant conversation={conversation} />
                )}
              </Messages>
            </>
          )}
        </QueryState>
      </div>
      <div className="flex flex-col gap-2 border-t bg-background px-4 pt-3 pb-[calc(0.75rem+env(safe-area-inset-bottom))]">
        <Progress
          answer={answer}
          onConnect={() => chats.connectAgain(id)}
          stop={
            canStop && (
              <Button
                type="button"
                variant="outline"
                disabled={stop.isPending}
                onClick={() =>
                  stop.mutate(run!.run_id, {
                    onSuccess: () => document.getElementById('chat')?.focus(),
                    onError: (error) => void toast.error(messageOf(error)),
                  })
                }
              >
                {stop.isPending ? 'Stopping…' : 'Stop'}
              </Button>
            )
          }
        />
        <Announcement answer={answer} />
        {isReadOnly ? (
          <>
            <p className="mx-auto w-full max-w-3xl text-muted-foreground">
              You can read this chat, but not write in it any more.
            </p>
            {draft && <UnsentText text={draft} />}
          </>
        ) : (
          <Composer
            draft={draft}
            problem={problem}
            isSending={answer?.phase === 'sending'}
            canSend={canSend && !busy}
            onWrite={(text) => chats.write(id, text)}
            onSend={() => {
              showEnd()
              chats.send(id)
            }}
          />
        )}
      </div>
    </>
  )
}

const isNewProblem = ({ area, scope, linked_complaint_id }: Conversation) =>
  area === 'customer' && scope === 'complaint' && linked_complaint_id === null

const HowToReport = () => (
  <>
    <p>Tell us what is wrong, and with which equipment.</p>
    <p>
      You can also{' '}
      <Link
        to="/customer/complaints/new"
        className="inline-flex min-h-6 items-center rounded-sm underline outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        use the form
      </Link>
      , for example to send photos.
    </p>
  </>
)

/** A customer can always go on without the chat. */
function WithoutAssistant({ conversation }: { conversation: Conversation }) {
  const { area, linked_complaint_id: complaintId } = conversation
  if (area !== 'customer') return null
  return (
    <Button asChild variant="outline" className="mr-auto">
      {complaintId ? (
        <Link to={customerComplaintPath(complaintId)}>Open the complaint</Link>
      ) : (
        <Link to="/customer/complaints/new">Report a problem with the form</Link>
      )}
    </Button>
  )
}

const PROGRESS: Partial<Record<Answer['phase'], string>> = {
  writing: 'The assistant is writing…',
  reconnecting: 'The connection was lost. Connecting again…',
  lost: 'The connection was lost. The answer is not: it goes on and is saved.',
}

interface ProgressProps {
  answer: Answer | null
  stop: ReactNode
  onConnect: () => void
}

function Progress({ answer, stop, onConnect }: ProgressProps) {
  const text = answer && PROGRESS[answer.phase]
  if (!text) return null
  return (
    <div className="mx-auto flex min-h-11 w-full max-w-3xl flex-wrap items-center justify-between gap-2 md:min-h-9">
      <p className="text-sm text-muted-foreground">{text}</p>
      <div className="flex gap-2">
        {answer.phase === 'lost' && (
          <Button type="button" variant="outline" onClick={onConnect}>
            Connect again
          </Button>
        )}
        {stop}
      </div>
    </div>
  )
}

function newsOf(card: Card) {
  switch (card.card_type) {
    case 'status_update':
      return card.summary
    case 'information_request':
      return card.request?.prompt
    case 'confirmation':
      return card.action?.state === 'open' && 'It waits for you to confirm it or to say no.'
  }
}

/** For screen readers: a card that came while the chat was open. */
function CardNews({ messages }: { messages: Message[] }) {
  // Earlier messages can be loaded later, and they are no news.
  const [last] = useState(messages.at(-1)?.message_id)
  const since = messages.slice(messages.findIndex(({ message_id }) => message_id === last) + 1)
  const card = since.findLast((message) => message.card)?.card
  const text = card && newsOf(card)
  return (
    <p role="status" aria-label="New cards in this chat" className="sr-only">
      {card && [card.title, text].filter(Boolean).join(' ')}
    </p>
  )
}

/** For screen readers: the finished answer, once and whole. */
function Announcement({ answer }: { answer: Answer | null }) {
  // An answer that had ended before the chat was opened is no news.
  const [first] = useState(answer)
  let text: string | null = null
  if (answer && answer !== first) {
    text =
      answer.phase === 'ended'
        ? [answer.text, outcomeText(answer.outcome, answer.error)].filter(Boolean).join(' ')
        : (PROGRESS[answer.phase] ?? null)
  }
  return (
    <p role="status" aria-label="News in this chat" className="sr-only">
      {text}
    </p>
  )
}
