import type { ComponentProps, ReactNode, Ref } from 'react'
import { CircleAlert, MessagesSquare, Pencil, Search, Sparkles } from 'lucide-react'
import { DateTime } from '@/components/date-time'
import { IconSpot } from '@/components/icon-spot'
import { LoadMore } from '@/components/load-more'
import { Sources } from '@/features/knowledge/sources'
import { ChatCard } from './cards'
import type { Answer, ToolCall } from './chats'
import type { Card, Message, Run } from './queries'
import { changesSomething, outcomeText, toolText } from './words'

interface MessagesProps {
  chatId: string
  messages: Message[]
  query: Parameters<typeof LoadMore>[0]['query']
  /** Shown as long as the messages from the server do not have it. */
  answer: Answer | null
  newestRun: Run | null
  /** Instead of the usual text, as long as there is nothing. */
  empty?: ReactNode
  /** Below the last message. */
  children?: ReactNode
  ref?: Ref<HTMLElement>
}

/**
 * The browser keeps a reversed column at its end while an answer grows, and what the person
 * reads stays where it is when earlier messages are added above.
 *
 * Nothing here is announced: a screen reader would read every piece of an answer. The chat says
 * the finished one once.
 */
export function Messages({
  chatId,
  messages,
  query,
  answer,
  newestRun,
  empty,
  children,
  ref,
}: MessagesProps) {
  const entries = entriesOf(messages, answer, newestRun)
  return (
    <section
      ref={ref}
      aria-label="Messages"
      // So that the keyboard can scroll it.
      tabIndex={0}
      className="flex min-h-0 flex-1 flex-col-reverse overflow-y-auto overscroll-contain p-4 outline-none focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:ring-inset"
    >
      <div className="mx-auto mb-auto flex w-full max-w-3xl flex-col gap-4">
        {messages.length > 0 && (
          <LoadMore
            query={query}
            label="Load earlier"
            end="This is the beginning of the conversation."
          />
        )}
        {entries.length === 0 && (
          <div className="flex flex-col items-center gap-3 py-8 text-center text-muted-foreground">
            <IconSpot icon={MessagesSquare} className="size-16" />
            {empty ? (
              <div>{empty}</div>
            ) : (
              <p>There are no messages yet. Write the first one below.</p>
            )}
          </div>
        )}
        {entries.map(({ key, ...entry }) => {
          if ('card' in entry) return <ChatCard key={key} chatId={chatId} {...entry} />
          return 'tools' in entry ? <Reply key={key} {...entry} /> : <Own key={key} {...entry} />
        })}
        {children}
      </div>
    </section>
  )
}

type CardEntry = { card: Card; at: string; isNewest: boolean }
type Entry = { key: string } & (OwnProps | ReplyProps | CardEntry)

/**
 * The messages, and what the server does not have among them yet. Both have the same key, so
 * the finished answer takes the place of the growing one without a jump.
 */
function entriesOf(messages: Message[], answer: Answer | null, newestRun: Run | null): Entry[] {
  const newestStatus = messages.findLast(({ card }) => card?.card_type === 'status_update')
  const entries = messages.map((message): Entry => {
    const { message_id: key, content: text, created_at: at } = message
    if (message.type === 'user') return { key, text, at }
    if (message.card) return { key, card: message.card, at, isNewest: message === newestStatus }
    const error = message.run_id === newestRun?.run_id ? newestRun?.error_code : null
    const tools = message.tool_calls.map(({ tool_call_id, tool_name, status }) => ({
      id: tool_call_id,
      name: tool_name,
      status,
    }))
    const { sources } = message
    return { key, text, at, tools, sources, note: outcomeText(message.outcome, error) }
  })
  // Until the server has the message, it is only in the field.
  if (!answer || answer.phase === 'sending') return entries
  const isNew = (id: string | null) => !messages.some(({ message_id }) => message_id === id)
  const { question, messageId, text, tools, sources, outcome, error, phase } = answer
  if (question && isNew(question.id)) {
    entries.push({ key: question.id ?? 'question', text: question.text })
  }
  if (isNew(messageId)) {
    const isGrowing = phase !== 'ended'
    const note = outcomeText(outcome, error)
    entries.push({ key: messageId ?? 'answer', text, tools, sources, note, isGrowing })
  }
  return entries
}

const TEXT = 'wrap-anywhere whitespace-pre-wrap'

interface OwnProps {
  text: string
  at?: string
}

function Own({ text, at }: OwnProps) {
  return (
    <div className="ml-auto max-w-[85%] rounded-2xl rounded-br-sm bg-primary px-4 py-2.5 text-primary-foreground">
      <span className="sr-only">You wrote:</span>
      <p className={TEXT}>{text}</p>
      {at && (
        <p className="mt-1 text-xs">
          <DateTime at={at} />
        </p>
      )}
    </div>
  )
}

interface ReplyProps {
  text: string
  tools: ToolCall[]
  sources: ComponentProps<typeof Sources>['sources'] | null
  note: string | null
  at?: string
  isGrowing?: boolean
}

function Reply({ text, tools, sources, note, at, isGrowing = false }: ReplyProps) {
  return (
    <div className="mr-auto flex max-w-[92%] min-w-0 items-end gap-2">
      <IconSpot icon={Sparkles} className="size-8" />
      <div className="flex min-w-0 flex-col gap-1.5 rounded-2xl rounded-bl-sm border bg-card px-4 py-2.5">
        <span className="sr-only">The assistant wrote:</span>
        {text && <p className={TEXT}>{text}</p>}
        {!text && isGrowing && (
          <div aria-hidden className="my-2 h-2.5 w-16 overflow-hidden rounded-full bg-muted">
            <div className="h-full w-2/5 rounded-full bg-liquid motion-safe:animate-flow" />
          </div>
        )}
        {sources && sources.length > 0 && <Sources sources={sources} />}
        {sources?.length === 0 && (
          <p className="text-sm text-muted-foreground">This answer names no source.</p>
        )}
        {tools.length > 0 && (
          <ul aria-label="What was done for this answer" className="text-sm text-muted-foreground">
            {tools.map((tool) => {
              const Icon = changesSomething(tool.name) ? Pencil : Search
              return (
                <li key={tool.id} className="flex items-start gap-1.5">
                  <Icon aria-hidden className="mt-0.5 size-4 shrink-0" />
                  {toolText(tool)}
                </li>
              )
            })}
          </ul>
        )}
        {note && (
          <p className="flex items-start gap-1.5 text-sm font-medium">
            <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
            {note}
          </p>
        )}
        {at && (
          <p className="text-xs text-muted-foreground">
            <DateTime at={at} />
          </p>
        )}
      </div>
    </div>
  )
}
