import {
  useInfiniteQuery,
  useQuery,
  type InfiniteData,
  type QueryClient,
} from '@tanstack/react-query'
import type { Role } from '@/features/identity/use-me'
import { useApi } from '@/lib/api/api-context'
import { send, type Api, type Schemas } from '@/lib/api/client'
import type { ApiError } from '@/lib/api/errors'
import { CHAT_INTERVAL, QUEUE_INTERVAL } from '@/lib/query/intervals'
import { useAction } from '@/lib/query/use-action'
import { usePages } from '@/lib/query/use-pages'

export type ListedConversation = Schemas['ConversationOut']
export type Conversation = Schemas['ConversationDetails']
export type Message = Schemas['MessageOut']
export type Run = Schemas['RunOut']
type MessagePage = Schemas['MessagePage']

const conversationKey = (id: string) => ['conversation', id]
const messagesKey = (id: string) => ['messages', id]
const LIST = 'conversations'

/** The last used first. */
export function useConversations(area: Role, text: string) {
  const api = useApi()
  return usePages<ListedConversation>(
    [LIST, area, text],
    (cursor, signal) =>
      send(
        api.GET('/api/v1/conversations', {
          params: { query: { area, q: text || undefined, cursor } },
          signal,
        }),
      ),
    { refetchInterval: QUEUE_INTERVAL },
  )
}

export function useConversation(id: string) {
  const api = useApi()
  return useQuery<Conversation, ApiError>({
    queryKey: conversationKey(id),
    staleTime: 0,
    refetchInterval: CHAT_INTERVAL,
    queryFn: ({ signal }) =>
      send(
        api.GET('/api/v1/conversations/{conversation_id}', {
          params: { path: { conversation_id: id } },
          signal,
        }),
      ),
  })
}

/** The oldest first. The next page has the messages before these. */
export function useMessages(id: string) {
  const api = useApi()
  return useInfiniteQuery<MessagePage, ApiError, Message[], string[], string | undefined>({
    queryKey: messagesKey(id),
    // A message never changes. New ones are added by `loadNewer`.
    staleTime: Infinity,
    queryFn: ({ pageParam, signal }) =>
      send(
        api.GET('/api/v1/conversations/{conversation_id}/messages', {
          params: { path: { conversation_id: id }, query: { cursor: pageParam } },
          signal,
        }),
      ),
    initialPageParam: undefined,
    getNextPageParam: (earliest) => earliest.next_cursor ?? undefined,
    select: ({ pages }) => pages.toReversed().flatMap(({ items }) => items),
  })
}

type Messages = InfiniteData<MessagePage, string | undefined>

/** Adds what was written since. Two calls at the same time add nothing twice. */
export async function loadNewer(queries: QueryClient, api: Api, id: string) {
  const queryKey = messagesKey(id)
  for (;;) {
    const last = queries.getQueryData<Messages>(queryKey)?.pages[0]?.items.at(-1)
    if (!last) return queries.invalidateQueries({ queryKey })
    const newer = await send(
      api.GET('/api/v1/conversations/{conversation_id}/messages', {
        params: { path: { conversation_id: id }, query: { after_message_id: last.message_id } },
      }),
    )
    queries.setQueryData<Messages>(queryKey, (now) => {
      const newest = now?.pages[0]
      if (!newest) return now
      const known = new Set(newest.items.map(({ message_id }) => message_id))
      const added = newer.items.filter(({ message_id }) => !known.has(message_id))
      if (added.length === 0) return now
      const page = { ...newest, items: [...newest.items, ...added] }
      return { ...now, pages: [page, ...now.pages.slice(1)] }
    })
    if (!newer.has_newer || newer.items.length === 0) return
  }
}

/** After something has happened in a chat: its state, its messages, and its place in the list. */
export async function refreshChat(queries: QueryClient, api: Api, id: string) {
  // What fails here is tried again by the open screen.
  await Promise.allSettled([
    queries.invalidateQueries({ queryKey: conversationKey(id) }),
    queries.invalidateQueries({ queryKey: [LIST] }),
    loadNewer(queries, api, id),
  ])
}

const header = (key: string) => ({ 'Idempotency-Key': key })

/** The one that exists about this complaint or job, or a new one. */
export function useOpenConversation() {
  const api = useApi()
  return useAction((body: Schemas['ConversationOpen'], key) =>
    send(api.POST('/api/v1/conversations', { params: { header: header(key) }, body })),
  )
}

export function useRename(id: string) {
  const api = useApi()
  return useAction((body: Schemas['ConversationRename']) =>
    send(
      api.PATCH('/api/v1/conversations/{conversation_id}', {
        params: { path: { conversation_id: id } },
        body,
      }),
    ),
  )
}

export function useStop(id: string) {
  const api = useApi()
  return useAction((runId: string, key) =>
    send(
      api.POST('/api/v1/conversations/{conversation_id}/runs/{run_id}/cancel', {
        params: { path: { conversation_id: id, run_id: runId }, header: header(key) },
      }),
    ),
  )
}
