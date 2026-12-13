import { useMemo, useState } from 'react'
import { ClerkFailed, useAuth } from '@clerk/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { Navigate, Outlet } from 'react-router'
import { LoadingPage, Notice } from '@/components/layout/notice'
import { Button } from '@/components/ui/button'
import { ApiContext } from '@/lib/api/api-context'
import { createApi } from '@/lib/api/client'
import { createQueryClient } from '@/lib/query/query-client'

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

export function RequireSession() {
  const { isLoaded, userId } = useAuth()
  if (!isLoaded) {
    return (
      <>
        <SignInUnavailable />
        <LoadingPage />
      </>
    )
  }
  if (!userId) return <Navigate to="/sign-in" replace />
  // A new person gets a new, empty cache, so nothing of the last one can be shown.
  return <SignedInPages key={userId} />
}

function SignedInPages() {
  const [organizationId, setOrganizationId] = useState<string | null>(null)
  // The same for another organization. Without the key, open screens would keep the old cache.
  return (
    <OrganizationPages
      key={organizationId}
      organizationId={organizationId}
      onChoose={setOrganizationId}
    />
  )
}

interface OrganizationPagesProps {
  organizationId: string | null
  onChoose: (organizationId: string) => void
}

function OrganizationPages({ organizationId, onChoose }: OrganizationPagesProps) {
  const { getToken } = useAuth()
  const [client] = useState(createQueryClient)
  const api = useMemo(() => createApi({ getToken, organizationId }), [getToken, organizationId])
  return (
    <QueryClientProvider client={client}>
      <ApiContext value={api}>
        <Outlet context={onChoose} />
      </ApiContext>
    </QueryClientProvider>
  )
}
