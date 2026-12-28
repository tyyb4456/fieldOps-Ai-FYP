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

export function createQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { staleTime: 30_000, retry: worthRetrying },
      // A change is never kept for later without the person knowing (Doc 10 §13).
      mutations: { networkMode: 'always', retry: worthRetrying },
    },
  })
}
