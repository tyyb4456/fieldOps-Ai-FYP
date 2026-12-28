import { ApiError } from '@/lib/api/errors'
import {
  connectionLost,
  readAnswer,
  type AnswerEvent,
  type AnswerSource,
  type Bytes,
} from './answer-stream'

const encoder = new TextEncoder()

const event = (id: number, name: string, data: object) =>
  `event: ${name}\ndata: ${JSON.stringify(data)}\nid: ${id}\n\n`

const STARTED = event(1, 'message_started', {
  message_id: 'm2',
  conversation_id: 'c1',
  run_id: 'r1',
  user_message_id: 'm1',
})
const delta = (id: number, text: string) =>
  event(id, 'text_delta', { message_id: 'm2', delta: text })
const completed = (id: number) =>
  event(id, 'message_completed', { message_id: 'm2', finish_reason: 'completed' })

/** A connection that gives these pieces. Then it closes, breaks, or says nothing any more. */
function connection(pieces: (string | Uint8Array)[], end: 'close' | 'break' | 'silent' = 'close') {
  return new ReadableStream<Uint8Array>({
    // One piece for each reading, so nothing is lost when it breaks.
    pull(controller) {
      const piece = pieces.shift()
      if (piece !== undefined) {
        controller.enqueue(typeof piece === 'string' ? encoder.encode(piece) : piece)
      } else if (end === 'close') controller.close()
      else if (end === 'break') controller.error(new TypeError('network error'))
      else return new Promise(() => {})
    },
  })
}

type Reply = Bytes | Error

/** Reads an answer from these connections, one after the other. */
function reading(replies: Reply[], abort = new AbortController()) {
  const asked: string[] = []
  const events: AnswerEvent[] = []
  let broken = 0
  const next = async (what: string) => {
    asked.push(what)
    const reply = replies.shift()
    if (!reply) throw new Error(`unexpected: ${what}`)
    if (reply instanceof Error) throw reply
    return reply
  }
  const source: AnswerSource = {
    start: () => next('start'),
    resume: (runId, after) => next(`${runId} after ${after}`),
  }
  const reading = readAnswer(
    source,
    { onEvents: (arrived) => events.push(...arrived), onBroken: () => broken++ },
    { runId: null, last: 0 },
    abort.signal,
  ).then(
    () => 'ended',
    (error: unknown) => error,
  )
  /** Lets the time pass until it is over. */
  const result = async () => {
    let isOver = false
    void reading.then(() => (isOver = true))
    while (!isOver) await vi.advanceTimersByTimeAsync(250)
    return reading
  }
  return { asked, events, result, broken: () => broken, abort }
}

const textOf = (events: AnswerEvent[]) =>
  events.map((one) => (one.name === 'text_delta' ? one.data.delta : '')).join('')

beforeEach(() => void vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }))
afterEach(() => void vi.useRealTimers())

it('reads an answer to its last event', async () => {
  const { result, events, asked } = reading([
    connection([STARTED, ': ping\n\n', delta(2, 'Hel'), delta(3, 'lo') + completed(4)]),
  ])

  expect(await result()).toBe('ended')
  expect(events.map(({ name }) => name)).toEqual([
    'message_started',
    'text_delta',
    'text_delta',
    'message_completed',
  ])
  expect(textOf(events)).toBe('Hello')
  expect(asked).toEqual(['start'])
})

it('puts a letter together that was cut in the middle', async () => {
  const bytes = encoder.encode(STARTED + delta(2, 'Grüße 👋') + completed(3))
  const { result, events } = reading([
    connection(Array.from(bytes, (_, at) => bytes.slice(at, at + 1))),
  ])

  expect(await result()).toBe('ended')
  expect(textOf(events)).toBe('Grüße 👋')
})

it.each(['close', 'break'] as const)(
  'asks for the rest after a connection that ends with "%s" in the middle of an event',
  async (end) => {
    const { result, events, asked, broken } = reading([
      connection([STARTED + delta(2, 'one '), delta(3, 'two ').slice(0, 30)], end),
      connection([delta(3, 'two ') + delta(4, 'three') + completed(5)]),
    ])

    expect(await result()).toBe('ended')
    expect(textOf(events)).toBe('one two three')
    expect(asked).toEqual(['start', 'r1 after 2'])
    expect(broken()).toBe(1)
  },
)

it('shows nothing twice, and asks again when something is missing', async () => {
  const { result, events, asked } = reading([
    connection([STARTED + delta(2, 'one ') + delta(4, 'three')]),
    connection([STARTED + delta(2, 'one ') + delta(3, 'two ') + delta(4, 'three') + completed(5)]),
  ])

  expect(await result()).toBe('ended')
  expect(textOf(events)).toBe('one two three')
  expect(asked).toEqual(['start', 'r1 after 2'])
})

it('counts events that it does not know', async () => {
  const { result, events, asked } = reading([
    connection([STARTED + event(2, 'agent_status', { any: 'thing' }) + completed(3)]),
  ])

  expect(await result()).toBe('ended')
  expect(events.map(({ name }) => name)).toEqual(['message_started', 'message_completed'])
  expect(asked).toEqual(['start'])
})

it('starts again in the same way when the connection breaks before the first event', async () => {
  const { result, asked } = reading([
    connectionLost(),
    connection([]),
    connection([STARTED + completed(2)]),
  ])

  expect(await result()).toBe('ended')
  expect(asked).toEqual(['start', 'start', 'start'])
})

it('gives up after some tries', async () => {
  const { result, asked } = reading(Array.from({ length: 9 }, connectionLost))
  expect(await result()).toMatchObject({ code: 'NETWORK_ERROR' })
  expect(asked).toHaveLength(3)

  const later = reading([
    connection([STARTED + delta(2, 'one')]),
    ...Array.from({ length: 9 }, connectionLost),
  ])
  expect(await later.result()).toMatchObject({ code: 'NETWORK_ERROR' })
  expect(later.asked).toHaveLength(6)
})

it.each([
  ['RATE_LIMITED', 429],
  ['RUN_IN_PROGRESS', 409],
  ['CHAT_UNAVAILABLE', 503],
])('does not repeat what was refused with %s', async (code, status) => {
  const { result, asked } = reading([new ApiError(status, code, 'No.')])

  expect(await result()).toMatchObject({ code })
  expect(asked).toEqual(['start'])
})

it('waits as long as the server says, and then reads further', async () => {
  const tooMany = new ApiError(429, 'RATE_LIMITED', 'No.', null, { retry_after_seconds: 40 })
  const { result, asked, events } = reading([
    connection([STARTED + delta(2, 'one')]),
    tooMany,
    connection([completed(3)]),
  ])
  await vi.advanceTimersByTimeAsync(30_000)
  expect(asked).toEqual(['start', 'r1 after 2'])

  expect(await result()).toBe('ended')
  expect(asked).toEqual(['start', 'r1 after 2', 'r1 after 2'])
  expect(textOf(events)).toBe('one')
})

it('does not wait for ever on a dead connection', async () => {
  const { result, asked } = reading([connection([STARTED], 'silent'), connection([completed(2)])])

  expect(await result()).toBe('ended')
  expect(asked).toEqual(['start', 'r1 after 1'])
})

it('stops when nobody needs it any more', async () => {
  const { result, abort, asked, broken } = reading([
    connection([STARTED]),
    connection([completed(2)]),
  ])
  await vi.advanceTimersByTimeAsync(100)
  expect(broken()).toBe(1)
  abort.abort()

  expect(await result()).toMatchObject({ name: 'AbortError' })
  expect(asked).toEqual(['start'])
})
