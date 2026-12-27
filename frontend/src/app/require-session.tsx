import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { ClerkFailed, useAuth } from '@clerk/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { Navigate, Outlet, useLocation, useNavigate, type Location } from 'react-router'
import { LoadingPage, Notice } from '@/components/layout/notice'
import { Toaster } from '@/components/toaster'
import { Button } from '@/components/ui/button'
import { ChatsProvider } from '@/features/conversations/chats-provider'
import type { Role } from '@/features/identity/use-me'
import { ApiContext } from '@/lib/api/api-context'
import { createApi } from '@/lib/api/client'
import { createQueryClient } from '@/lib/query/query-client'
import { forgetChoice, readChoice, saveChoice } from '@/lib/session/choice'
import { SessionGate } from './session-gate'

/** Shown when Clerk's script does not load, for example without an internet connection. */
export function SignInUnavailable() {
  return (
    <ClerkFailed>
      <Notice title="Sign-in is not available" alert>
        <p>The sign-in service could not be loaded. Check your connection and try again.</p>
        <Button onClick={() => window.location.reload()}>Try again</Button>
      </Notice>
    </ClerkFailed>
  )
}

/** The sign-in form leads back to this page, for example the one of a link in an email. */
function signInFor({ pathname, search }: Location) {
  if (pathname === '/') return '/sign-in'
  const page = window.location.origin + pathname + search
  return `/sign-in?${new URLSearchParams({ redirect_url: page })}`
}

export function RequireSession() {
  const { isLoaded, userId } = useAuth()
  const location = useLocation()
  const signedOut = isLoaded && !userId
  const [wasSignedIn, setWasSignedIn] = useState(false)
  if (userId && !wasSignedIn) setWasSignedIn(true)

  useEffect(() => {
    if (signedOut) forgetChoice()
  }, [signedOut])

  if (!isLoaded) {
    return (
      <>
        <SignInUnavailable />
        <LoadingPage />
      </>
    )
  }
  // After somebody has signed out, the next person must not land on their page.
  if (!userId) return <Navigate to={wasSignedIn ? '/sign-in' : signInFor(location)} replace />
  // A new person gets a new, empty cache, so nothing of the last one can be shown.
  return <SignedInPages key={userId} userId={userId} />
}

function SignedInPages({ userId }: { userId: string }) {
  const navigate = useNavigate()
  const [choice, setChoice] = useState(() => readChoice(userId))

  const choose = useCallback(
    (organizationId: string | null) => {
      saveChoice(userId, { organizationId })
      setChoice((now) => ({ ...now, organizationId }))
    },
    [userId],
  )
  const switchTo = useCallback(
    (organizationId: string) => {
      // The open page belongs to the other organization.
      void navigate('/', { replace: true })
      choose(organizationId)
    },
    [choose, navigate],
  )
  const rememberArea = useCallback(
    (area: Role) => {
      saveChoice(userId, { area })
      setChoice((now) => ({ ...now, area }))
    },
    [userId],
  )

  return (
    // The same for another organization. Without the key, open screens would keep the old cache.
    <OrganizationData key={choice.organizationId} organizationId={choice.organizationId}>
      <SessionGate
        organizationId={choice.organizationId}
        onChoose={choose}
        onSwitch={switchTo}
        lastArea={choice.area}
        rememberArea={rememberArea}
      >
        <Outlet />
        <Toaster />
      </SessionGate>
    </OrganizationData>
  )
}

interface OrganizationDataProps {
  organizationId: string | null
  children: ReactNode
}

function OrganizationData({ organizationId, children }: OrganizationDataProps) {
  const { getToken } = useAuth()
  const [client] = useState(createQueryClient)
  const api = useMemo(() => createApi({ getToken, organizationId }), [getToken, organizationId])
  return (
    <QueryClientProvider client={client}>
      <ApiContext value={api}>
        <ChatsProvider>{children}</ChatsProvider>
      </ApiContext>
    </QueryClientProvider>
  )
}
