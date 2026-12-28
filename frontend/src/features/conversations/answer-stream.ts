/**
 * The stream of one answer (Doc 09 §9), from the first event to the last. A broken connection is
 * repaired here: whoever listens gets every event once and in order.
 */

import { ApiError } from '@/lib/api/errors'
import type { paths } from '@/lib/api/schema'
import { SseParser, type SseEvent } from '@/lib/streaming/sse'

type Payloads =
  paths['/api/v1/conversations/{conversation_id}/messages']['post']['responses'][200]['content']['text/event-stream']

export type AnswerEvent = {
  [Name in keyof Payloads]: { name: Name; data: Payloads[Name] }
}[keyof Payloads]

/** All others are for a later version of the app. */
const KNOWN: Record<keyof Payloads, true> = {
  message_started: true,
  text_delta: true,
  sources: true,
  tool_call_started: true,
  tool_result: true,
  card_posted: true,
  message_completed: true,
  stream_error: true,
}

export type Bytes = ReadableStream<Uint8Array>

export interface AnswerSource {
  /** Asks for the answer. Used until its first event has arrived, so it must be safe to repeat. */
  start: (signal: AbortSignal) => Promise<Bytes>
  /** Only what came after the event with this number. */
  resume: (runId: string, after: number, signal: AbortSignal) => Promise<Bytes>
}

export interface AnswerListener {
  /** Everything that arrived together, so the screen is drawn once for it. */
  onEvents: (events: AnswerEvent[]) => void
  /** The connection broke, and this is being repaired. The next events mean that it worked. */
  onBroken: () => void
}

/** In milliseconds. How long to wait before each new try, as long as nothing arrives. */
const WAITS = [500, 1_000, 2_000, 4_000, 8_000]
/** Before the first event, the person still waits to see their own message. */
const TRIES_TO_START = 2
/** The server gives a sign of life every 15 seconds. */
const SILENCE = 40_000

export const connectionLost = () =>
  new ApiError(0, 'NETWORK_ERROR', 'The connection to the server was lost.')

/** How far the answer was read. Give it in again to go on there. */
export interface Position {
  runId: string | null
  /** The number of the last event. */
  last: number
}

/**
 * Ends after the last event. Throws the refusal of the server, or `connectionLost` when all
 * tries failed. Throws an `AbortError` when `signal` says so.
 */
export async function readAnswer(
  source: AnswerSource,
  { onEvents, onBroken }: AnswerListener,
  position: Position,
  signal: AbortSignal,
): Promise<void> {
  let failures = 0

  /** `gap`: something is missing, so it must be asked for again. */
  const take = (arrived: SseEvent[]): 'ended' | 'gap' | null => {
    const events: AnswerEvent[] = []
    const before = position.last
    let result: 'ended' | 'gap' | null = null
    for (const { name, data, id } of arrived) {
      const number = Number(id)
      // Seen before the connection broke.
      if (number <= position.last) continue
      if (number !== position.last + 1) {
        result = 'gap'
        break
      }
      position.last = number
      if (!(name in KNOWN)) continue
      const event = { name, data: JSON.parse(data) } as AnswerEvent
      if (event.name === 'message_started') position.runId = event.data.run_id
      events.push(event)
      if (event.name === 'message_completed' || event.name === 'stream_error') {
        result = 'ended'
        break
      }
    }
    if (position.last > before) failures = 0
    if (events.length > 0) onEvents(events)
    return result
  }

  for (;;) {
    let problem: ApiError
    const attempt = new AbortController()
    const stop = () => attempt.abort(signal.reason)
    signal.addEventListener('abort', stop)
    try {
      signal.throwIfAborted()
      const bytes = await (position.runId
        ? source.resume(position.runId, position.last, attempt.signal)
        : source.start(attempt.signal))
      if (await readUntil(bytes, take)) return
      problem = connectionLost()
    } catch (error) {
      signal.throwIfAborted()
      if (error instanceof ApiError && !isWorthWaiting(error, position)) throw error
      problem = error instanceof ApiError ? error : connectionLost()
    } finally {
      signal.removeEventListener('abort', stop)
      attempt.abort()
    }
    if (failures >= (position.runId ? WAITS.length : TRIES_TO_START)) throw problem
    onBroken()
    const wait = (problem.isTooMany && problem.details.retry_after_seconds) || 0
    await pause(Math.max(WAITS[failures++]!, wait * 1_000), signal)
  }
}

/**
 * CHAT_UNAVAILABLE has a 5xx, but nobody will answer in the next seconds either. Too many messages
 * is a limit for an hour, and the person should know. But an answer that has begun is only read
 * further: that is limited for a minute at most.
 */
function isWorthWaiting(error: ApiError, { runId }: Position) {
  if (error.isTooMany) return runId !== null
  return error.isTemporary && error.code !== 'CHAT_UNAVAILABLE'
}

/** True when the last event came. False when the connection ended before it. */
async function readUntil(
  bytes: Bytes,
  take: (events: SseEvent[]) => 'ended' | 'gap' | null,
): Promise<boolean> {
  const reader = bytes.getReader()
  const decoder = new TextDecoder()
  const parser = new SseParser()
  try {
    for (;;) {
      const { done, value } = await notSilent(reader.read())
      if (done) return false
      const result = take(parser.push(decoder.decode(value, { stream: true })))
      if (result) return result === 'ended'
    }
  } finally {
    // It may be broken already.
    reader.cancel().catch(() => {})
  }
}

/** A phone that changes its network often notices nothing. Then the reading would never end. */
function notSilent<T>(reading: Promise<T>): Promise<T> {
  let timer: ReturnType<typeof setTimeout>
  const silence = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(connectionLost()), SILENCE)
  })
  return Promise.race([reading, silence]).finally(() => clearTimeout(timer))
}

function pause(time: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const stop = () => {
      clearTimeout(timer)
      reject(signal.reason)
    }
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', stop)
      resolve()
    }, time)
    signal.addEventListener('abort', stop, { once: true })
  })
}
