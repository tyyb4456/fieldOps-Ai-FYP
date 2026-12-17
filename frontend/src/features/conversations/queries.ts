import {
  replaceEqualDeep,
  useInfiniteQuery,
  useQuery,
  useQueryClient,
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
export type Card = NonNullable<Message['card']>
export type QuestionCard = Extract<Card, { card_type: 'information_request' }>
export type StatusCard = Extract<Card, { card_type: 'status_update' }>
export type ConfirmationCard = Extract<Card, { card_type: 'confirmation' }>
export type Prepared = NonNullable<ConfirmationCard['action']>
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

type Messages = InfiniteData<MessagePage, string | undefined>

/** A card shows the state of now. Until this is over, others can change it. */
const isOpen = ({ card }: Message) => {
  if (card?.card_type === 'information_request') return card.request?.status === 'open'
  if (card?.card_type === 'confirmation') return card.action?.state === 'open'
  return card?.status === 'pending'
}

const hasOpenCard = (data: Messages | undefined) =>
  !!data?.pages.some(({ items }) => items.some(isOpen))

/** How many the server gives at once, and how many at most. */
const PAGE = 25
const MOST = 100

/**
 * Messages that were loaded again bring their cards up to date. What was added in the meantime,
 * or is older than what came now, stays.
 */
export function merge(before: Messages | undefined, now: Messages): Messages {
  const newest = before?.pages[0]
  if (!before || !newest) return now
  const fresh = new Map(now.pages.flatMap(({ items }) => items).map((one) => [one.message_id, one]))
  const first = now.pages.at(-1)?.items[0]
  const start = before.pages.at(-1)?.items[0]
  const isShorter =
    first?.message_id !== start?.message_id &&
    before.pages.some(({ items }) =>
      items.some(({ message_id }) => message_id === first?.message_id),
    )
  const known = new Set(before.pages.flatMap(({ items }) => items).map((one) => one.message_id))
  const end = now.pages[0]?.items.at(-1)
  let merged = now
  if (isShorter) {
    const pages = before.pages.map((page) => ({
      ...page,
      items: page.items.map((one) => fresh.get(one.message_id) ?? one),
    }))
    const added = [...fresh.values()].filter(({ message_id }) => !known.has(message_id))
    pages[0] = { ...pages[0]!, items: [...pages[0]!.items, ...added] }
    merged = { ...before, pages }
  } else if (end) {
    const at = newest.items.findIndex(({ message_id }) => message_id === end.message_id)
    const later = at < 0 ? [] : newest.items.slice(at + 1)
    if (later.length > 0) {
      const page = { ...now.pages[0]!, items: [...now.pages[0]!.items, ...later] }
      merged = { ...now, pages: [page, ...now.pages.slice(1)] }
    }
  }
  return replaceEqualDeep(before, merged)
}

/** The oldest first. The next page has the messages before these. */
export function useMessages(id: string) {
  const api = useApi()
  const queries = useQueryClient()
  return useInfiniteQuery<MessagePage, ApiError, Message[], string[], string | undefined>({
    queryKey: messagesKey(id),
    // A message never changes, and new ones are added by `loadNewer`. Only cards change.
    staleTime: ({ state }) => (hasOpenCard(state.data) ? 0 : Infinity),
    refetchInterval: ({ state }) => hasOpenCard(state.data) && CHAT_INTERVAL,
    // Also called with what `select` made of them.
    structuralSharing: (before, now) =>
      Array.isArray(now)
        ? replaceEqualDeep(before, now)
        : merge(before as Messages | undefined, now as Messages),
    queryFn: ({ pageParam, signal }) => {
      // All that were added at the end too, so their cards are loaded again with them.
      const shown = queries.getQueryData<Messages>(messagesKey(id))?.pages[0]?.items.length ?? 0
      const limit = !pageParam && shown > PAGE ? Math.min(shown, MOST) : undefined
      return send(
        api.GET('/api/v1/conversations/{conversation_id}/messages', {
          params: { path: { conversation_id: id }, query: { cursor: pageParam, limit } },
          signal,
        }),
      )
    },
    initialPageParam: undefined,
    getNextPageParam: (earliest) => earliest.next_cursor ?? undefined,
    select: ({ pages }) => pages.toReversed().flatMap(({ items }) => items),
  })
}

/** Adds what was written since. Two calls at the same time add nothing twice. */
export async function loadNewer(queries: QueryClient, api: Api, id: string) {
  const queryKey = messagesKey(id)
  let hasCard = false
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
    hasCard ||= newer.items.some(({ card }) => card !== null)
    if (!newer.has_newer || newer.items.length === 0) break
  }
  // What has happened can also be the end of an older card.
  if (hasCard) await queries.invalidateQueries({ queryKey })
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

/** What the person has seen on the card, and chosen. Not what will be saved. */
type Click = Partial<Schemas['ActionConfirm']>

/** The buttons of a card that the assistant has prepared. They are in an open chat only. */
export function useConfirmAction(conversationId: string) {
  const api = useApi()
  return useAction(({ actionId, ...click }: { actionId: string } & Click, key) =>
    send(
      api.POST('/api/v1/conversations/{conversation_id}/actions/{action_id}/confirm', {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
          header: header(key),
        },
        body: click,
      }),
    ),
  )
}

export function useRefuseAction(conversationId: string) {
  const api = useApi()
  return useAction((actionId: string, key) =>
    send(
      api.POST('/api/v1/conversations/{conversation_id}/actions/{action_id}/refuse', {
        params: {
          path: { conversation_id: conversationId, action_id: actionId },
          header: header(key),
        },
      }),
    ),
  )
}
