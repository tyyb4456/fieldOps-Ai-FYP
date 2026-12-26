/**
 * What the chats of this person have in memory: the text that is not sent yet, and the answer
 * that is being written. It lives as long as the person works in this organization, so nothing
 * of it is lost when they look at another page. Messages are not kept here: they come from the
 * server, also the finished answer (Doc 10 §8.3).
 */

import type { NamedSource } from '@/features/knowledge/sources'
import type { QueryClient } from '@tanstack/react-query'
import { send, type Api, type Schemas } from '@/lib/api/client'
import { ApiError, messageOf } from '@/lib/api/errors'
import { newKey } from '@/lib/query/use-action'
import {
  connectionLost,
  readAnswer,
  type AnswerEvent,
  type AnswerSource,
  type Position,
} from './answer-stream'
import { refreshChat, type Run } from './queries'

export interface ToolCall {
  id: string
  name: string
  status: Schemas['ToolStatus']
}

export interface Answer {
  /**
   * `lost`: it could not be connected again for now. The answer itself goes on.
   * `ended`: it stays until the messages from the server have it.
   */
  phase: 'sending' | 'writing' | 'reconnecting' | 'lost' | 'ended'
  runId: string | null
  messageId: string | null
  /** The message that it answers, until the messages from the server have it. */
  question: { id: string | null; text: string } | null
  text: string
  tools: ToolCall[]
  /** Null: nothing was said about them. */
  sources: NamedSource[] | null
  outcome: Schemas['RunOutcome'] | null
  error: Schemas['RunError'] | null
}

export interface ChatState {
  draft: string
  answer: Answer | null
  /** Why a message or another try was not accepted. */
  problem: string | null
}

const NOTHING: ChatState = { draft: '', answer: null, problem: null }

const NEW: Answer = {
  phase: 'sending',
  runId: null,
  messageId: null,
  question: null,
  text: '',
  tools: [],
  sources: null,
  outcome: null,
  error: null,
}

export const isActive = (run: Pick<Run, 'status'> | null | undefined) =>
  run?.status === 'queued' || run?.status === 'running'

/** Nothing else can be sent until this is over. */
export const isBusy = (answer: Answer | null) => answer !== null && answer.phase !== 'ended'

/** What the answer is after this event. */
export function after(answer: Answer, event: AnswerEvent): Answer {
  switch (event.name) {
    case 'message_started': {
      const { run_id, message_id, user_message_id } = event.data
      const question = answer.question && { ...answer.question, id: user_message_id }
      return { ...answer, runId: run_id, messageId: message_id, question }
    }
    case 'text_delta':
      return { ...answer, text: answer.text + event.data.delta }
    case 'sources':
      return { ...answer, sources: [...(answer.sources ?? []), ...event.data.sources] }
    case 'tool_call_started': {
      const { tool_call_id: id, tool_name: name } = event.data
      return { ...answer, tools: [...answer.tools, { id, name, status: 'running' }] }
    }
    case 'tool_result': {
      const { tool_call_id, status } = event.data
      const tools = answer.tools.map((tool) =>
        tool.id === tool_call_id ? { ...tool, status } : tool,
      )
      return { ...answer, tools }
    }
    case 'card_posted':
      // It is a message of its own.
      return answer
    case 'message_completed':
      return { ...answer, phase: 'ended', outcome: event.data.finish_reason }
    case 'stream_error': {
      const { code: error } = event.data
      const outcome = error === 'ANSWER_INTERRUPTED' ? 'interrupted' : 'failed'
      return { ...answer, phase: 'ended', outcome, error }
    }
  }
}

interface Request {
  path: { conversation_id: string }
  header: { 'Idempotency-Key': string }
}

export class Chats {
  private api!: Api
  private readonly queries: QueryClient
  private readonly states = new Map<string, ChatState>()
  private readonly listeners = new Set<() => void>()
  private readonly reading = new Map<string, { position: Position; abort: AbortController }>()
  /**
   * The key of what was sent last, as long as nobody knows whether it has arrived. Sending the
   * same again uses it, so the message is not saved twice.
   */
  private readonly unanswered = new Map<string, { what: string; key: string }>()

  constructor(queries: QueryClient) {
    this.queries = queries
  }

  /** The client of the person. It asks for a new token with each request. */
  connectTo(api: Api) {
    this.api = api
  }

  readonly subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => void this.listeners.delete(listener)
  }

  state(id: string): ChatState {
    return this.states.get(id) ?? NOTHING
  }

  write(id: string, draft: string) {
    this.change(id, { draft })
  }

  /** The draft stays until the server has the message. */
  send(id: string) {
    const { draft, answer } = this.state(id)
    const text = draft.trim()
    if (!text || isBusy(answer)) return
    void this.ask(id, `send ${text}`, text, (params, signal) =>
      send(
        this.api.POST('/api/v1/conversations/{conversation_id}/messages', {
          params,
          body: { message: text },
          parseAs: 'stream',
          signal,
        }),
      ),
    )
  }

  /** Another answer to the same message. */
  tryAgain(id: string, runId: string) {
    if (isBusy(this.state(id).answer)) return
    void this.ask(id, `try again ${runId}`, null, ({ path, header }, signal) =>
      send(
        this.api.POST('/api/v1/conversations/{conversation_id}/runs/{run_id}/retry', {
          params: { path: { ...path, run_id: runId }, header },
          parseAs: 'stream',
          signal,
        }),
      ),
    )
  }

  /** Whenever the server says what the newest run is. It may be from another tab or device. */
  saw(id: string, run: Run) {
    const { answer } = this.state(id)
    if (answer?.runId === run.run_id) {
      if (answer.phase === 'lost') this.connectAgain(id)
      return
    }
    if (!isActive(run) || (isBusy(answer) && answer?.phase !== 'lost')) return
    const { run_id: runId, message_id: messageId } = run
    this.show(id, { ...NEW, phase: 'writing', runId, messageId })
    void this.follow(id, { runId, last: 0 })
  }

  connectAgain(id: string) {
    const { answer } = this.state(id)
    const position = this.reading.get(id)?.position
    if (answer?.phase !== 'lost' || !position) return
    this.show(id, { ...answer, phase: 'reconnecting' })
    void this.follow(id, position)
  }

  /** The person has left. Answers go on at the server. */
  stop() {
    for (const { abort } of this.reading.values()) abort.abort()
  }

  private async ask(
    id: string,
    what: string,
    question: string | null,
    start: (request: Request, signal: AbortSignal) => Promise<unknown>,
  ) {
    const open = this.unanswered.get(id)
    const key = open?.what === what ? open.key : newKey()
    this.unanswered.set(id, { what, key })
    const before = this.state(id).answer
    this.change(id, {
      answer: { ...NEW, question: question === null ? null : { id: null, text: question } },
      problem: null,
    })
    const request = { path: { conversation_id: id }, header: { 'Idempotency-Key': key } }
    const refused = await this.read(id, { runId: null, last: 0 }, (signal) =>
      start(request, signal),
    )
    if (!refused) return
    if (!refused.isTemporary) this.unanswered.delete(id)
    this.change(id, { answer: before, problem: messageOf(refused) })
    // Perhaps it did arrive, or something else is the reason that the screen does not show yet.
    await this.refresh(id)
  }

  private async follow(id: string, position: Position) {
    await this.read(id, position, () => Promise.reject(connectionLost()))
  }

  /** Returns why the answer has not even started. Everything later is shown as its phase. */
  private async read(
    id: string,
    position: Position,
    start: (signal: AbortSignal) => Promise<unknown>,
  ): Promise<ApiError | null> {
    this.reading.get(id)?.abort.abort()
    const abort = new AbortController()
    this.reading.set(id, { position, abort })
    const source: AnswerSource = {
      start: async (signal) => bytes(await start(signal)),
      resume: async (run_id, last, signal) =>
        bytes(
          await send(
            this.api.GET('/api/v1/conversations/{conversation_id}/runs/{run_id}/events', {
              params: { path: { conversation_id: id, run_id }, header: { 'Last-Event-ID': last } },
              parseAs: 'stream',
              signal,
            }),
          ),
        ),
    }
    try {
      await readAnswer(
        source,
        {
          onEvents: (events) => this.took(id, events),
          onBroken: () => {
            const { answer } = this.state(id)
            if (answer && position.runId) this.show(id, { ...answer, phase: 'reconnecting' })
          },
        },
        position,
        abort.signal,
      )
    } catch (failure) {
      if (abort.signal.aborted) return null
      const error = failure instanceof ApiError ? failure : connectionLost()
      const { answer } = this.state(id)
      if (!position.runId || !answer) return error
      // Too old to be followed, or gone. The messages have what there is.
      this.show(id, { ...answer, phase: error.isOutdated ? 'ended' : 'lost' })
    }
    await this.refresh(id)
    return null
  }

  private took(id: string, events: AnswerEvent[]) {
    const { answer: before, draft } = this.state(id)
    if (!before) return
    const answer = events.reduce(after, { ...before, phase: 'writing' } as Answer)
    const hasStarted = before.phase === 'sending'
    const wasSent = hasStarted && draft.trim() === before.question?.text
    this.change(id, {
      answer,
      draft: wasSent ? '' : draft,
      problem: answer.phase === 'ended' ? null : this.state(id).problem,
    })
    if (hasStarted) this.unanswered.delete(id)
    // Now the server says that it can be stopped, or it has a card. At its end the answer is
    // refreshed anyway.
    const isNews = hasStarted || events.some(({ name }) => name === 'card_posted')
    if (isNews && answer.phase !== 'ended') void this.refresh(id)
  }

  private refresh(id: string) {
    return refreshChat(this.queries, this.api, id)
  }

  private show(id: string, answer: Answer) {
    this.change(id, { answer })
  }

  private change(id: string, change: Partial<ChatState>) {
    this.states.set(id, { ...this.state(id), ...change })
    for (const listener of this.listeners) listener()
  }
}

/** The type of the contract describes the events, and `parseAs` gives their bytes. */
const bytes = (data: unknown) => data as ReadableStream<Uint8Array>
