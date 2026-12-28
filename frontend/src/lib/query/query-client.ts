import { QueryClient } from '@tanstack/react-query'
import { ApiError } from '@/lib/api/errors'

const MAX_RETRIES = 2

/**
 * A refusal stays a refusal. Only network and server problems are worth another try. With too many
 * requests, more of them at once would not help.
 */
export function worthRetrying(failures: number, error: Error) {
  return (
    failures < MAX_RETRIES && error instanceof ApiError && error.isTemporary && !error.isTooMany
  )
}

/**
 * The server can say when another try makes sense, and it does not say the same to everybody. So
 * they do not all come back together (ADR 0016). Otherwise 1 second, and then 2.
 */
export function waitBefore(failures: number, error: Error) {
  const seconds = error instanceof ApiError ? error.details.retry_after_seconds : null
  return seconds ? seconds * 1_000 : 1_000 * 2 ** failures
}

export function createQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { staleTime: 30_000, retry: worthRetrying, retryDelay: waitBefore },
      // A change is never kept for later without the person knowing (Doc 10 §13).
      mutations: { networkMode: 'always', retry: worthRetrying, retryDelay: waitBefore },
    },
  })
}
