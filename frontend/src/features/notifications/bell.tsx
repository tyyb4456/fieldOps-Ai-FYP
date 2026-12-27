import { Bell as BellIcon } from 'lucide-react'
import { Link, useLocation } from 'react-router'
import type { Role } from '@/features/identity/use-me'
import { notificationsPath } from './paths'
import { useUnreadCount } from './queries'
import { PAGE_TITLE, shortNumber, UNREAD } from './words'

/** On a phone, an icon in the bar on top. In the sidebar, a row with its name. */
export function Bell({ area }: { area: Role }) {
  const { pathname } = useLocation()
  // Without an answer there is no number. The page itself says what went wrong.
  const { data: unread = 0 } = useUnreadCount()
  const path = notificationsPath(area)
  return (
    <Link
      to={path}
      aria-current={pathname.replace(/\/$/, '') === path ? 'page' : undefined}
      className="relative -mr-2 flex size-11 shrink-0 items-center justify-center rounded-lg text-sm ring-sidebar-ring outline-none focus-visible:ring-3 aria-[current=page]:bg-sidebar-accent aria-[current=page]:font-semibold md:mr-0 md:w-full md:justify-start md:gap-3 md:px-3 md:hover:bg-sidebar-accent"
    >
      <BellIcon aria-hidden className="size-5 shrink-0" />
      <span className="max-md:sr-only">{PAGE_TITLE}</span>{' '}
      {unread > 0 && (
        <span className="flex h-5 min-w-5 items-center justify-center rounded-full bg-attention px-1 text-xs font-semibold text-attention-foreground tabular-nums max-md:absolute max-md:top-0.5 max-md:left-1/2 md:ml-auto">
          {shortNumber(unread)} <span className="sr-only">{UNREAD}</span>
        </span>
      )}
    </Link>
  )
}
