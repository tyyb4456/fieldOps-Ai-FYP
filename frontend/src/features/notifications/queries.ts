import { useQuery } from '@tanstack/react-query'
import { useApi } from '@/lib/api/api-context'
import { send, type Schemas } from '@/lib/api/client'
import type { ApiError } from '@/lib/api/errors'
import { QUEUE_INTERVAL } from '@/lib/query/intervals'
import { useAction } from '@/lib/query/use-action'
import { usePages } from '@/lib/query/use-pages'

export type Notification = Schemas['NotificationOut']
export type NotificationType = Notification['type']

/** For the bell. The number is about all roles of the person. */
export function useUnreadCount() {
  const api = useApi()
  return useQuery<number, ApiError>({
    queryKey: ['notifications', 'unread'],
    refetchInterval: QUEUE_INTERVAL,
    queryFn: async ({ signal }) =>
      (await send(api.GET('/api/v1/notifications/unread', { signal }))).unread,
  })
}

/** The newest first. */
export function useNotifications() {
  const api = useApi()
  return usePages<Notification>(
    ['notifications', 'list'],
    (cursor, signal) =>
      send(api.GET('/api/v1/notifications', { params: { query: { cursor } }, signal })),
    // Always new when somebody opens it, so it has what the bell has counted.
    { refetchInterval: QUEUE_INTERVAL, staleTime: 0 },
  )
}

export function useMarkRead() {
  const api = useApi()
  return useAction((id: string) =>
    send(
      api.PUT('/api/v1/notifications/{notification_id}/read', {
        params: { path: { notification_id: id } },
      }),
    ),
  )
}

/** All up to the newest one on the screen. What comes in the meantime stays unread. */
export function useMarkAllRead() {
  const api = useApi()
  return useAction((newestId: string) =>
    send(api.PUT('/api/v1/notifications/read', { body: { up_to: newestId } })),
  )
}
