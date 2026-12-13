import { useState } from 'react'
import { ClerkFailed, useAuth } from '@clerk/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Navigate, Outlet } from 'react-router'
import { LoadingPage, Notice } from '@/components/layout/notice'
import { Button } from '@/components/ui/button'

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
  const [client] = useState(
    () => new QueryClient({ defaultOptions: { queries: { staleTime: 30_000 } } }),
  )
  return (
    <QueryClientProvider client={client}>
      <Outlet />
    </QueryClientProvider>
  )
}
