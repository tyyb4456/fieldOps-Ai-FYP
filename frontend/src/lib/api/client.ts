/** The typed client. Its types come from the OpenAPI document: see `api-types/` (ADR 0007). */

import createClient, { type Middleware } from 'openapi-fetch'
import { ApiError, type ErrorDetails } from './errors'
import type { components, paths } from './schema'

export type Schemas = components['schemas']

interface Connection {
  /** Clerk's `getToken`. The token is asked for on every request and never stored. */
  getToken: () => Promise<string | null>
  organizationId: string | null
}

function baseUrl() {
  // The paths in the document start with /api already.
  const base = (import.meta.env.VITE_API_BASE_URL || '/api')
    .replace(/\/$/, '')
    .replace(/\/api$/, '')
  return new URL(base || '/', window.location.origin).href
}

export function createApi({ getToken, organizationId }: Connection) {
  const identify: Middleware = {
    async onRequest({ request }) {
      const token = await getToken()
      if (token) request.headers.set('Authorization', `Bearer ${token}`)
      if (organizationId) request.headers.set('X-Organization-Id', organizationId)
      return request
    },
  }
  const api = createClient<paths>({
    baseUrl: baseUrl(),
    // Looked up at every call, so tests can replace it.
    fetch: (request) => globalThis.fetch(request),
  })
  api.use(identify)
  return api
}

export type Api = ReturnType<typeof createApi>

interface Answer<T> {
  data?: T
  error?: unknown
  response: Response
}

interface Envelope {
  error?: {
    code?: string
    message?: string
    request_id?: string | null
    details?: ErrorDetails
  }
}

/** Something in front of the backend refused it, for example a proxy. It has no text of ours. */
function tooManyFor(response: Response) {
  const seconds = Number(response.headers.get('Retry-After')) || null
  const when = seconds
    ? seconds > 90
      ? `in ${Math.ceil(seconds / 60)} minutes`
      : `in ${seconds} ${seconds === 1 ? 'second' : 'seconds'}`
    : 'in a minute'
  return new ApiError(
    429,
    'RATE_LIMITED',
    `Too many requests in a short time. Try again ${when}.`,
    response.headers.get('X-Request-ID'),
    { retry_after_seconds: seconds },
  )
}

/** Waits for the answer. Everything that went wrong becomes an `ApiError`. 204 has no data. */
export async function send<T>(request: Promise<Answer<T>>): Promise<T> {
  let answer: Answer<T>
  try {
    answer = await request
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    if (error instanceof TypeError) {
      throw new ApiError(0, 'NETWORK_ERROR', 'The server could not be reached.')
    }
    throw new ApiError(0, 'UNKNOWN_ERROR', 'Something went wrong.')
  }

  const { data, response } = answer
  if (response.ok && (data !== undefined || response.status === 204)) return data as T
  const error = (answer.error as Envelope | undefined)?.error
  if (response.status === 429 && !error?.code) throw tooManyFor(response)
  throw new ApiError(
    response.ok ? 0 : response.status,
    error?.code ?? 'UNKNOWN_ERROR',
    error?.message ?? 'Something went wrong.',
    error?.request_id ?? response.headers.get('X-Request-ID'),
    error?.details,
  )
}
