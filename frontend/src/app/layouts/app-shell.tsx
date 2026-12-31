import { Suspense, useEffect, useRef } from 'react'
import { SignOutButton } from '@clerk/react'
import { Link, Outlet, useLocation } from 'react-router'
import { areaPath, isCurrent, NAVIGATION } from '@/app/areas'
import { ErrorBoundary } from '@/components/error-boundary'
import { LoadingState } from '@/components/states'
import { chatPlace } from '@/features/conversations/paths'
import { inOrder, ROLE_NAMES } from '@/features/identity/roles'
import { useSession } from '@/features/identity/session'
import type { Role } from '@/features/identity/use-me'
import { Bell } from '@/features/notifications/bell'
import { useIsWide } from '@/lib/use-is-wide'
import { cn } from '@/lib/utils'
import { OfflineBanner } from './offline-banner'

/** Phone: a bar on top and the navigation at the bottom. From 768px: a sidebar. */
export function AppShell({ area }: { area: Role }) {
  const { pathname } = useLocation()
  const { me } = useSession()
  const main = useFocusAfterNavigation(pathname)
  const isWide = useIsWide()
  const chat = me.chat_areas.includes(area) ? chatPlace(area, pathname) : null
  const isChatOpen = chat === 'chat'
  // A chat fills the screen and scrolls inside, so the field to write in is always there.
  const isFull = isChatOpen || (chat === 'list' && isWide)

  return (
    <div
      data-area={area}
      className={cn(
        'md:grid md:grid-cols-[15rem_1fr] print:block',
        isFull ? 'flex h-dvh flex-col md:grid-rows-[minmax(0,1fr)]' : 'min-h-svh',
      )}
    >
      <a
        href="#content"
        className="sr-only z-50 rounded-lg bg-background px-4 py-3 text-foreground focus:not-sr-only focus:fixed focus:top-2 focus:left-2"
      >
        Skip to content
      </a>
      <header className="bg-sidebar text-sidebar-foreground max-md:rounded-b-3xl md:sticky md:top-0 md:flex md:h-svh md:flex-col md:gap-6 md:p-4 print:hidden">
        <div className="flex min-h-14 items-center justify-between gap-x-3 gap-y-1 px-4 py-2 max-md:flex-wrap md:flex-col md:items-stretch md:gap-3 md:p-0">
          <p className="min-w-28 flex-1 md:min-w-0 md:flex-none md:px-3 md:pt-2">
            <span className="block truncate font-heading text-lg font-semibold">FieldOps AI</span>
            <OrganizationName />
          </p>
          <Bell area={area} />
          <TopLinks area={area} />
          <AreaSwitch area={area} />
        </div>
        <Navigation area={area} isHiddenOnPhone={isChatOpen} />
        <Person area={area} />
      </header>
      <div className={cn('min-w-0', isFull && 'flex min-h-0 flex-1 flex-col')}>
        <OfflineBanner />
        <main
          id="content"
          ref={main}
          tabIndex={-1}
          className={cn(
            'outline-none',
            isFull
              ? 'flex min-h-0 flex-1 flex-col'
              : // Room for the navigation at the bottom of a phone.
                'mx-auto px-4 pt-6 pb-[calc(7rem+env(safe-area-inset-bottom))] md:px-8 md:py-8',
            !isFull && (area === 'admin' ? 'max-w-7xl' : 'max-w-3xl'),
          )}
        >
          {/* The list beside a chat stays when another one is opened, and a chat when a tablet
              is turned. */}
          <ErrorBoundary key={chat ? 'chats' : pathname}>
            <Suspense fallback={<LoadingState />}>
              <Outlet />
            </Suspense>
          </ErrorBoundary>
        </main>
      </div>
    </div>
  )
}

/** A new page starts at its beginning, also for the keyboard and a screen reader. */
function useFocusAfterNavigation(pathname: string) {
  const main = useRef<HTMLElement>(null)
  const last = useRef(pathname)
  useEffect(() => {
    if (last.current === pathname) return
    last.current = pathname
    window.scrollTo(0, 0)
    const start = document.getElementById('chat') ?? main.current
    start?.focus({ preventScroll: true })
  }, [pathname])
  return main
}

function OrganizationName() {
  const { organization } = useSession()
  return <span className="block truncate text-sm opacity-80">{organization.name}</span>
}

/** Only for a person with several roles. */
function AreaSwitch({ area }: { area: Role }) {
  const { me } = useSession()
  if (me.roles.length < 2) return null
  return (
    <nav aria-label="Switch role" className="flex shrink-0 rounded-lg bg-sidebar-accent p-1">
      {inOrder(me.roles).map((role) => (
        <Link
          key={role}
          to={areaPath(role)}
          aria-current={role === area ? 'true' : undefined}
          className="flex min-h-11 flex-1 items-center justify-center rounded-md px-3 text-sm ring-sidebar-ring outline-none focus-visible:ring-3 aria-[current]:bg-sidebar-primary aria-[current]:font-medium aria-[current]:text-sidebar-primary-foreground md:min-h-9"
        >
          {ROLE_NAMES[role]}
        </Link>
      ))}
    </nav>
  )
}

/** On a phone, what has no room at the bottom. */
function TopLinks({ area }: { area: Role }) {
  const { pathname } = useLocation()
  return NAVIGATION[area]
    .filter(({ onTop }) => onTop)
    .map(({ icon: Icon, ...item }) => (
      <Link
        key={item.to}
        to={item.to}
        aria-label={item.label}
        aria-current={isCurrent(item, pathname) ? 'page' : undefined}
        className="-mr-2 flex size-11 shrink-0 items-center justify-center rounded-lg ring-sidebar-ring outline-none focus-visible:ring-3 aria-[current=page]:bg-sidebar-accent md:hidden"
      >
        <Icon aria-hidden className="size-5" />
      </Link>
    ))
}

interface NavigationProps {
  area: Role
  isHiddenOnPhone: boolean
}

function Navigation({ area, isHiddenOnPhone }: NavigationProps) {
  const { pathname } = useLocation()
  const { me } = useSession()
  const hasChat = me.chat_areas.includes(area)
  const items = NAVIGATION[area].filter(({ needsChat }) => !needsChat || hasChat)
  return (
    <nav
      aria-label="Main"
      className={cn(
        'max-md:fixed max-md:inset-x-2 max-md:bottom-[calc(0.5rem+env(safe-area-inset-bottom))] max-md:z-40 max-md:rounded-3xl max-md:p-1 max-md:text-foreground max-md:glass md:flex-1',
        isHiddenOnPhone && 'max-md:hidden',
      )}
    >
      <ul className="flex md:flex-col md:gap-1">
        {items.map(({ icon: Icon, ...item }) => (
          <li
            key={item.to}
            className={cn('min-w-0 flex-1 md:flex-none', item.onTop && 'max-md:hidden')}
          >
            <Link
              to={item.to}
              aria-current={isCurrent(item, pathname) ? 'page' : undefined}
              className="flex min-h-14 flex-col items-center justify-center gap-1 rounded-[1.25rem] text-xs ring-ring outline-none ring-inset focus-visible:ring-3 aria-[current=page]:bg-area aria-[current=page]:font-medium aria-[current=page]:text-area-foreground max-md:tracking-tight md:min-h-11 md:flex-row md:justify-start md:gap-3 md:rounded-lg md:px-3 md:text-sm md:ring-sidebar-ring md:not-aria-[current=page]:opacity-80 md:not-aria-[current=page]:hover:bg-sidebar-accent md:not-aria-[current=page]:hover:opacity-100"
            >
              <Icon aria-hidden className="size-5 shrink-0" />
              {item.label}
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  )
}

/** On a phone, this is on the profile page. */
function Person({ area }: { area: Role }) {
  const { me } = useSession()
  return (
    <div className="hidden flex-col gap-1 border-t border-sidebar-border px-3 pt-4 text-sm md:flex">
      <Link to={`${areaPath(area)}/profile`} className="truncate font-medium hover:underline">
        {me.user.display_name}
      </Link>
      <SignOutButton>
        <button className="min-h-9 self-start underline underline-offset-4 opacity-80 hover:opacity-100">
          Sign out
        </button>
      </SignOutButton>
    </div>
  )
}
