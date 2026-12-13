/** A small typed wrapper around fetch. Phase 4 adds types generated from OpenAPI (Doc 10 §3). */

const BASE_URL = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '')

interface ErrorEnvelope {
  error?: { code?: string; message?: string; request_id?: string | null }
}

/** Every failed request, with the stable code of Doc 09 §6. */
export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly requestId: string | null

  constructor(status: number, code: string, message: string, requestId: string | null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.requestId = requestId
  }
}

export interface ApiRequest {
  /** Clerk's `getToken`. The token is asked for on every request and never stored. */
  getToken: () => Promise<string | null>
  organizationId?: string | null
  signal?: AbortSignal
}

export async function apiGet<T>(
  path: string,
  { getToken, organizationId, signal }: ApiRequest,
): Promise<T> {
  const headers = new Headers({ Accept: 'application/json' })
  const token = await getToken()
  if (token) headers.set('Authorization', `Bearer ${token}`)
  if (organizationId) headers.set('X-Organization-Id', organizationId)

  let response: Response
  try {
    response = await fetch(`${BASE_URL}${path}`, { headers, signal })
  } catch (error) {
    if (signal?.aborted) throw error
    throw new ApiError(0, 'NETWORK_ERROR', 'The server could not be reached.', null)
  }

  const body: unknown = await response.json().catch(() => null)
  if (!response.ok || body === null) {
    const error = (body as ErrorEnvelope | null)?.error
    throw new ApiError(
      response.status,
      error?.code ?? 'UNKNOWN_ERROR',
      error?.message ?? 'Something went wrong.',
      error?.request_id ?? response.headers.get('X-Request-ID'),
    )
  }
  return body as T
}
