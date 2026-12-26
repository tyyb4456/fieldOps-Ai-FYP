import { http } from 'msw'
import type {
  ConfirmationCard,
  Conversation,
  Message,
  Prepared,
  QuestionCard,
  Run,
  StatusCard,
} from '@/features/conversations/queries'
import type { Role } from '@/features/identity/use-me'
import type { Question } from '@/features/questions/use-answer'
import type { Schemas } from '@/lib/api/client'
import { answerGet, answerPost, page, refusal, server, url } from './server'

/** A made-up chat, with a server that keeps its state as the real one does. */

export const CHAT_ID = 'b0000000-0000-4000-8000-000000000001'
const AT = '2026-12-01T09:00:00Z'

export const conversation = (change: Partial<Conversation> = {}): Conversation => ({
  conversation_id: CHAT_ID,
  scope: 'general',
  purpose: null,
  area: 'admin',
  title: 'New chat',
  status: 'active',
  linked_complaint_id: null,
  linked_complaint_reference: null,
  linked_work_order_id: null,
  linked_work_order_reference: null,
  linked_asset_id: null,
  last_message_preview: null,
  last_activity_at: AT,
  created_at: AT,
  version: 1,
  allowed_actions: ['rename', 'send_message'],
  newest_run: null,
  pinned_cards: [],
  ...change,
})

export const message = (change: Partial<Message> = {}): Message => ({
  message_id: 'm-old',
  type: 'user',
  content: 'An old question.',
  created_at: AT,
  run_id: null,
  outcome: null,
  tool_calls: [],
  card: null,
  sources: null,
  ...change,
})

export const reply = (change: Partial<Message> = {}): Message =>
  message({
    message_id: 'm-reply',
    type: 'assistant',
    content: 'An old answer.',
    run_id: 'run-old',
    outcome: 'completed',
    ...change,
  })

/** What an answer is based on. */
export const source = (change: Partial<Schemas['SourceOut']> = {}): Schemas['SourceOut'] => ({
  title: 'Pump P-1',
  version: 'Rev. A',
  page_start: 7,
  page_end: 8,
  state: 'current',
  document_id: 'd1',
  version_id: 'v1',
  ...change,
})

export type FakeCard = QuestionCard | StatusCard | ConfirmationCard
type Lines = NonNullable<QuestionCard['answer']>['lines']

/** A question that this person can answer. */
export const questionCard = (
  change: Partial<Question> = {},
  title = 'We have a question',
): QuestionCard => ({
  card_type: 'information_request',
  entity: { type: 'information_request', id: 'q1' },
  title,
  request: {
    id: 'q1',
    complaint_id: 'c1',
    complaint_reference: 'FO-7',
    work_order_id: null,
    kind: 'complaint_clarification',
    prompt: 'Which room?',
    fields: [
      {
        key: 'details',
        label: 'Your answer',
        type: 'string',
        required: true,
        hint: null,
        options: [],
      },
    ],
    status: 'open',
    due_at: null,
    created_at: AT,
    allowed_actions: ['answer'],
    ...change,
  },
  answer: null,
})

export const statusCard = (change: Partial<StatusCard> = {}): StatusCard => ({
  card_type: 'status_update',
  entity: { type: 'complaint', id: 'c1' },
  title: 'We accepted your complaint.',
  status: 'approved',
  version: 2,
  summary: null,
  reply: null,
  reopen_deadline: null,
  ...change,
})

/** Prepared by the assistant, and it waits for the customer. */
export const confirmationCard = (
  change: Partial<Prepared> | null = {},
  title = 'Cancel complaint FO-7?',
): ConfirmationCard => ({
  card_type: 'confirmation',
  entity: { type: 'prepared_action', id: change?.id ?? 'a1' },
  title,
  action: change && {
    id: 'a1',
    kind: 'cancel_complaint',
    title,
    state: 'open',
    end_reason: null,
    error_code: null,
    effect: 'cancelled',
    complaint_id: 'c1',
    complaint_reference: 'FO-7',
    complaint_status: 'pending_admin_review',
    version: 3,
    question: null,
    lines: [{ key: 'reason', label: 'Reason', value: 'Maine khud theek\nkar liya.' }],
    similar_complaints: [],
    asks_for_account: false,
    expires_at: '2026-12-02T09:00:00Z',
    closed_at: null,
    allowed_actions: ['confirm', 'refuse'],
    review: null,
    technician: null,
    not_eligible: null,
    job: null,
    said: null,
    changes: [],
    ...change,
  },
})

/** An admin's decision that the assistant has prepared (ADR 0012). */
export const decisionCard = (
  change: Partial<Prepared> = {},
  title = 'Reject complaint FO-7?',
): ConfirmationCard =>
  confirmationCard(
    {
      id: 'd1',
      kind: 'decide_review',
      effect: 'rejected',
      version: 1,
      lines: [{ key: 'comment', label: 'Reason', value: 'Ye warranty mein nahi hai.\nSorry.' }],
      review: { id: 'r1', type: 'complaint_review', kind: 'initial', decision: 'rejected' },
      ...change,
    },
    title,
  )

const encoder = new TextEncoder()
const line = (id: number, name: string, data: object) =>
  `event: ${name}\r\ndata: ${JSON.stringify(data)}\r\nid: ${id}\r\n\r\n`

/** One answer that the test writes step by step. Every connection to it gets what is there. */
class FakeRun {
  readonly run: Run
  readonly events: string[] = []
  private readonly open = new Set<ReadableStreamDefaultController<Uint8Array>>()
  text = ''
  isOver = false

  constructor(number: number, userMessageId: string) {
    this.run = {
      run_id: `run-${number}`,
      user_message_id: userMessageId,
      message_id: `answer-${number}`,
      status: 'running',
      error_code: null,
      created_at: AT,
      allowed_actions: ['cancel'],
    }
    this.event('message_started', {
      message_id: this.run.message_id,
      conversation_id: CHAT_ID,
      run_id: this.run.run_id,
      user_message_id: userMessageId,
    })
  }

  event(name: string, data: object) {
    this.events.push(line(this.events.length + 1, name, data))
    for (const controller of this.open) controller.enqueue(encoder.encode(this.events.at(-1)))
  }

  /** The connection, with everything after this number. */
  connect(after = 0) {
    let mine: ReadableStreamDefaultController<Uint8Array>
    const body = new ReadableStream<Uint8Array>({
      start: (controller) => {
        mine = controller
        for (const event of this.events.slice(after)) controller.enqueue(encoder.encode(event))
        if (this.isOver) controller.close()
        else this.open.add(controller)
      },
      cancel: () => void this.open.delete(mine),
    })
    return new Response(body, { headers: { 'Content-Type': 'text/event-stream' } })
  }

  /** The connections end in the middle of an event, and the answer goes on without them. */
  breakConnections(half = 'event: text_delta\r\ndata: {"mess') {
    for (const controller of this.open) {
      controller.enqueue(encoder.encode(half))
      controller.close()
    }
    this.open.clear()
  }

  closeAll() {
    this.isOver = true
    for (const controller of this.open) controller.close()
    this.open.clear()
  }
}

export class FakeChat {
  now: Conversation
  messages: Message[]
  runs: FakeRun[] = []
  /** Each key that came with a message or another try. */
  keys: (string | null)[] = []
  /** The `Last-Event-ID` of each connection to a running answer. */
  resumed: (string | null)[] = []
  /** What the next requests for an answer get instead of one. */
  refusals: (() => Response | Promise<Response>)[] = []
  /** True: nothing that belongs to a running answer can be reached. */
  isCutOff = false
  private clock = 0
  private readonly byKey = new Map<string | null, FakeRun>()

  constructor(change: Partial<Conversation> = {}, messages: Message[] = []) {
    this.now = conversation(change)
    this.messages = messages
    const path = `/conversations/${CHAT_ID}`
    answerGet('/conversations', () => page([this.now]))
    answerGet(path, () => Response.json(this.now))
    answerGet(`${path}/messages`, (request) => this.page(new URL(request.url).searchParams))
    server.use(
      http.post(url(`${path}/messages`), async ({ request }) => {
        const { message: content } = (await request.json()) as { message: string }
        return this.start(request, () => this.add(message({ content })).message_id)
      }),
      http.post(url(`${path}/runs/:id/retry`), ({ request }) =>
        this.start(request, () => this.last.run.user_message_id),
      ),
      http.get(url(`${path}/runs/:id/events`), ({ request, params }) => {
        const after = request.headers.get('Last-Event-ID')
        this.resumed.push(after)
        if (this.isCutOff) return Response.error()
        const run = this.runs.find((one) => one.run.run_id === params.id)
        return run ? run.connect(Number(after)) : refusal(409, 'RUN_EVENTS_EXPIRED')
      }),
    )
    answerPost(`${path}/runs/:id/cancel`, () => {
      this.end('cancelled')
      return Response.json(this.now)
    })
  }

  get last() {
    return this.runs.at(-1)!
  }

  add(new_: Message): Message {
    const saved = { ...new_, message_id: `m-${this.messages.length + 1}-${new_.message_id}` }
    this.messages.push(saved)
    this.touch()
    return saved
  }

  /** The backend posts a card. A running answer says so. */
  post(card: FakeCard) {
    const { message_id } = this.add(
      message({ message_id: 'card', type: 'card', content: card.title, card }),
    )
    const run = this.runs.at(-1)
    if (run && !run.isOver) run.event('card_posted', { message_id, card_type: card.card_type })
  }

  /** Nobody can answer this question any more. It is no news in the chat. */
  change(questionId: string, now: Partial<Question>, lines?: Lines) {
    this.messages = this.messages.map((one) => {
      const { card } = one
      if (card?.card_type !== 'information_request' || card.request?.id !== questionId) return one
      const answer = lines ? { lines, answered_by: 'Farah', answered_at: AT } : null
      const request = { ...card.request, allowed_actions: [], ...now }
      return { ...one, card: { ...card, request, answer } }
    })
  }

  /** What became of the prepared action. */
  decide(now: Partial<Prepared>): Prepared {
    let after: Prepared | null = null
    this.messages = this.messages.map((one) => {
      const { card } = one
      if (card?.card_type !== 'confirmation' || !card.action) return one
      after = { ...card.action, ...now }
      return { ...one, card: { ...card, action: after } }
    })
    return after!
  }

  /** Something has happened in the chat. */
  private touch(change: Partial<Conversation> = {}) {
    const last_activity_at = new Date(Date.parse(AT) + ++this.clock * 1000).toISOString()
    this.now = { ...this.now, last_activity_at, ...change }
  }

  private start(request: Request, question: () => string) {
    const key = request.headers.get('Idempotency-Key')
    this.keys.push(key)
    const known = this.byKey.get(key)
    if (known) return known.connect()
    const refused = this.refusals.shift()
    if (refused) return refused()
    return this.begin(question(), key).connect()
  }

  /** Also for an answer that was started in another tab. */
  begin(userMessageId: string, key: string | null = null) {
    const run = new FakeRun(this.runs.length + 1, userMessageId)
    this.runs.push(run)
    if (key) this.byKey.set(key, run)
    this.touch({ allowed_actions: ['rename'], newest_run: run.run })
    return run
  }

  say(delta: string) {
    this.last.text += delta
    this.last.event('text_delta', { message_id: this.last.run.message_id, delta })
  }

  end(
    status: 'completed' | 'cancelled' | 'failed' = 'completed',
    code: Schemas['RunError'] = 'ANSWER_FAILED',
    sources: Message['sources'] = null,
  ) {
    const { last } = this
    const { message_id, run_id } = last.run
    this.messages.push(reply({ message_id, run_id, content: last.text, outcome: status, sources }))
    this.touch({
      allowed_actions: ['rename', 'send_message'],
      newest_run: {
        ...last.run,
        status,
        error_code: status === 'failed' ? code : null,
        allowed_actions: status === 'completed' ? [] : ['retry'],
      },
    })
    if (status === 'failed') {
      last.event('stream_error', { message_id, code, message: 'Try again.' })
    } else last.event('message_completed', { message_id, finish_reason: status })
    last.closeAll()
  }

  private page(asked: URLSearchParams) {
    const after = asked.get('after_message_id')
    if (after) {
      const at = this.messages.findIndex(({ message_id }) => message_id === after)
      const items = this.messages.slice(at + 1)
      return Response.json({ items, next_cursor: null, has_newer: false })
    }
    const end = Number(asked.get('cursor') ?? this.messages.length)
    const start = Math.max(0, end - Number(asked.get('limit') ?? 25))
    return Response.json({
      items: this.messages.slice(start, end),
      next_cursor: start > 0 ? String(start) : null,
      has_newer: false,
    })
  }
}

export const chatPath = (area: Role, id = CHAT_ID) => `/${area}/conversations/${id}`
