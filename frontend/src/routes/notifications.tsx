import { toast } from 'sonner'
import { Page } from '@/components/layout/page'
import { Button } from '@/components/ui/button'
import { NotificationList } from '@/features/notifications/notification-list'
import { useMarkAllRead, useNotifications, useUnreadCount } from '@/features/notifications/queries'
import { PAGE_TITLE } from '@/features/notifications/words'
import { messageOf } from '@/lib/api/errors'

/** The same in every area: all notifications of the person, whatever role they are for. */
export function NotificationsRoute() {
  const query = useNotifications()
  const { data: unread = 0 } = useUnreadCount()
  const markAll = useMarkAllRead()
  const newest = query.data?.[0]
  const readAll = (newestId: string) =>
    markAll.mutate(newestId, {
      // The button goes away, and the keyboard would start at the top again.
      onSuccess: () => document.getElementById('content')?.focus({ preventScroll: true }),
      onError: (error) => void toast.error(messageOf(error)),
    })
  return (
    <Page
      title={PAGE_TITLE}
      action={
        newest &&
        unread > 0 && (
          <Button
            type="button"
            variant="outline"
            disabled={markAll.isPending}
            onClick={() => readAll(newest.notification_id)}
          >
            Mark all as read
          </Button>
        )
      }
    >
      <NotificationList query={query} />
    </Page>
  )
}
