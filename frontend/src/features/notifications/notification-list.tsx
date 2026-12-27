import { Link } from 'react-router'
import { DateOnly, DateTime } from '@/components/date-time'
import { LoadMore } from '@/components/load-more'
import { EmptyState, QueryState } from '@/components/states'
import { ROLE_NAMES } from '@/features/identity/roles'
import { useSession } from '@/features/identity/session'
import { cn } from '@/lib/utils'
import { targetOf } from './paths'
import { useMarkRead, useNotifications, type Notification } from './queries'
import { TITLES } from './words'

export function NotificationList({ query }: { query: ReturnType<typeof useNotifications> }) {
  const markRead = useMarkRead()
  return (
    <QueryState
      query={query}
      isEmpty={(items) => items.length === 0}
      empty={
        <EmptyState title="No notifications yet">
          We tell you here when something happens that is important for you.
        </EmptyState>
      }
    >
      {(items) => (
        <>
          <ul aria-label="Your notifications" className="flex flex-col gap-2">
            {items.map((item) => (
              <Item
                key={item.notification_id}
                item={item}
                onRead={() => {
                  if (!item.read_at) markRead.mutate(item.notification_id)
                }}
              />
            ))}
          </ul>
          <LoadMore query={query} />
        </>
      )}
    </QueryState>
  )
}

function Item({ item, onRead }: { item: Notification; onRead: () => void }) {
  const { me } = useSession()
  const target = targetOf(item)
  const isUnread = !item.read_at
  const title = (
    <>
      {isUnread && <span className="sr-only">New:</span>} {TITLES[item.type]}
    </>
  )
  // The whole card can be clicked.
  const name = cn(
    'text-left wrap-anywhere outline-none after:absolute after:inset-0',
    isUnread && 'font-semibold',
  )
  return (
    <li
      className={cn(
        'relative flex gap-3 rounded-lg border p-3 has-focus-visible:ring-3 has-focus-visible:ring-ring/50',
        isUnread ? 'border-primary/40 bg-accent' : 'bg-card',
        (target || isUnread) && 'hover:border-primary/50',
      )}
    >
      <span
        aria-hidden
        className={cn('mt-2 size-2 shrink-0 rounded-full', isUnread && 'bg-primary')}
      />
      <div className="min-w-0 flex-1">
        {target ? (
          <Link to={target} onClick={onRead} className={name}>
            {title}
          </Link>
        ) : isUnread ? (
          // Nothing to open, but the person can still say that they have read it.
          <button type="button" onClick={onRead} className={name}>
            {title}
            <span className="sr-only">. Mark as read</span>
          </button>
        ) : (
          <p className="wrap-anywhere">{title}</p>
        )}
        {item.closes_at && (
          <p className="mt-1 text-sm">
            Without an answer, we close the complaint on <DateOnly at={item.closes_at} />.
          </p>
        )}
        <p className="mt-1 text-xs text-muted-foreground">
          {item.reference}
          {me.roles.length > 1 && ` · ${ROLE_NAMES[item.area]}`}
          {' · '}
          <DateTime at={item.created_at} />
        </p>
      </div>
    </li>
  )
}
