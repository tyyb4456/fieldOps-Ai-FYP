import { Suspense, useEffect, useRef } from 'react'
import { SignOutButton } from '@clerk/react'
import { Link, Outlet, useLocation } from 'react-router'
import { areaPath, isCurrent, NAVIGATION } from '@/app/areas'
import { ErrorBoundary } from '@/components/error-boundary'
import { LoadingState } from '@/components/states'
import { inOrder, ROLE_NAMES } from '@/features/identity/roles'
import { useSession } from '@/features/identity/session'
import type { Role } from '@/features/identity/use-me'
import { cn } from '@/lib/utils'
import { OfflineBanner } from './offline-banner'

/** Phone: a bar on top and the navigation at the bottom. From 768px: a sidebar. */
export function AppShell({ area }: { area: Role }) {
  const { pathname } = useLocation()
  const main = useFocusAfterNavigation(pathname)

  return (
    <div className="min-h-svh md:grid md:grid-cols-[15rem_1fr]">
      <a
        href="#content"
        className="sr-only z-50 rounded-lg bg-background px-4 py-3 text-foreground focus:not-sr-only focus:fixed focus:top-2 focus:left-2"
      >
        Skip to content
      </a>
      <header className="bg-sidebar text-sidebar-foreground md:sticky md:top-0 md:flex md:h-svh md:flex-col md:gap-6 md:p-4">
        <div className="flex min-h-14 items-center justify-between gap-3 px-4 py-2 md:flex-col md:items-stretch md:p-0">
          <p className="min-w-0 md:px-3 md:pt-2">
            <span className="block font-semibold">FieldOps AI</span>
            <OrganizationName />
          </p>
          <AreaSwitch area={area} />
        </div>
        <Navigation area={area} />
        <Person area={area} />
      </header>
      <div className="min-w-0">
        <OfflineBanner />
        <main
          id="content"
          ref={main}
          tabIndex={-1}
          className={cn(
            // Room for the navigation at the bottom of a phone.
            'mx-auto px-4 pt-6 pb-[calc(6rem+env(safe-area-inset-bottom))] outline-none md:px-8 md:py-8',
            area === 'admin' ? 'max-w-7xl' : 'max-w-3xl',
          )}
        >
          <ErrorBoundary key={pathname}>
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
    main.current?.focus({ preventScroll: true })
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

function Navigation({ area }: { area: Role }) {
  const { pathname } = useLocation()
  return (
    <nav
      aria-label="Main"
      className="fixed inset-x-0 bottom-0 z-40 border-t border-sidebar-border bg-sidebar pb-[env(safe-area-inset-bottom)] md:static md:flex-1 md:border-0 md:pb-0"
    >
      <ul className="flex md:flex-col md:gap-1">
        {NAVIGATION[area].map(({ icon: Icon, ...item }) => (
          <li key={item.to} className="min-w-0 flex-1 md:flex-none">
            <Link
              to={item.to}
              aria-current={isCurrent(item, pathname) ? 'page' : undefined}
              className="flex min-h-14 flex-col items-center justify-center gap-1 px-1 text-xs opacity-80 ring-sidebar-ring outline-none ring-inset hover:opacity-100 focus-visible:ring-3 aria-[current=page]:font-semibold aria-[current=page]:opacity-100 aria-[current=page]:shadow-[inset_0_3px_0_var(--sidebar-ring)] md:min-h-11 md:flex-row md:justify-start md:gap-3 md:rounded-lg md:px-3 md:text-sm md:hover:bg-sidebar-accent md:aria-[current=page]:bg-sidebar-accent md:aria-[current=page]:shadow-none"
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
