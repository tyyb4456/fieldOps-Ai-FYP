import { useApi } from '@/lib/api/api-context'
import { send } from '@/lib/api/client'
import { QUEUE_INTERVAL } from '@/lib/query/intervals'
import { usePages } from '@/lib/query/use-pages'
import type { Question } from './use-answer'

/** What waits for this person in this role, also when they have other roles. */
export function useOpenQuestions(addressee: 'customer' | 'technician') {
  const api = useApi()
  return usePages<Question>(
    ['questions', addressee],
    (cursor, signal) =>
      send(
        api.GET('/api/v1/information-requests', {
          params: { query: { status: 'open', addressee, cursor } },
          signal,
        }),
      ),
    { refetchInterval: QUEUE_INTERVAL },
  )
}
