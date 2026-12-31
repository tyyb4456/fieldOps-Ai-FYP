import type { ReactNode } from 'react'
import { SignOutButton } from '@clerk/react'
import { Inbox, TriangleAlert, type LucideIcon } from 'lucide-react'
import { IconSpot } from '@/components/icon-spot'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { messageOf, type ApiError } from '@/lib/api/errors'

/** Holds the place of what comes, so the page does not jump. */
export function LoadingState({ rows = 3 }: { rows?: number }) {
  return (
    <div role="status" className="flex flex-col gap-3">
      <span className="sr-only">Loading…</span>
      {Array.from({ length: rows }, (_, row) => (
        <Skeleton
          key={row}
          className="h-24 w-full rounded-2xl bg-area/30 motion-reduce:animate-none"
        />
      ))}
    </div>
  )
}

interface EmptyStateProps {
  title: string
  icon?: LucideIcon
  children?: ReactNode
  action?: ReactNode
}

export function EmptyState({ title, icon = Inbox, children, action }: EmptyStateProps) {
  return (
    <div className="flex flex-col items-start gap-3 rounded-3xl border bg-card p-6">
      <IconSpot icon={icon} />
      <p className="font-heading text-xl font-semibold">{title}</p>
      {children && <div className="max-w-prose text-muted-foreground">{children}</div>}
      {action}
    </div>
  )
}

export function ErrorState({ error, onRetry }: { error: ApiError; onRetry?: () => void }) {
  const signedOut = error.code === 'AUTHENTICATION_REQUIRED'
  return (
    <div
      role="alert"
      className="flex flex-col items-start gap-3 rounded-3xl border border-destructive/40 bg-card p-6"
    >
      <TriangleAlert aria-hidden className="size-8 text-destructive" />
      <p className="font-heading text-xl font-semibold">
        {error.status === 404 ? 'This was not found' : 'This could not be loaded'}
      </p>
      <p className="max-w-prose text-muted-foreground">
        {signedOut ? 'Your session has ended. Sign out and sign in again.' : messageOf(error)}
      </p>
      {signedOut ? (
        <SignOutButton>
          <Button variant="outline">Sign out</Button>
        </SignOutButton>
      ) : (
        onRetry && (
          <Button type="button" variant="outline" onClick={onRetry}>
            Try again
          </Button>
        )
      )}
      {error.requestId && (
        <p className="text-xs text-muted-foreground">Reference: {error.requestId}</p>
      )}
    </div>
  )
}

interface QueryStateProps<T> {
  /** Of `useQuery` or `usePages`. */
  query: { data: T | undefined; error: ApiError | null; refetch: () => Promise<unknown> }
  loading?: ReactNode
  /** Shown instead of the data when `isEmpty` says so. */
  empty?: ReactNode
  isEmpty?: (data: T) => boolean
  children: (data: T) => ReactNode
}

/** Every screen that loads something uses this, so none forgets a state. */
export function QueryState<T>({ query, loading, empty, isEmpty, children }: QueryStateProps<T>) {
  const { data, error } = query
  const retry = () => void query.refetch()

  // A refusal also hides what was loaded before: the person may not see it any more.
  if (error && (data === undefined || !error.isTemporary)) {
    return <ErrorState error={error} onRetry={retry} />
  }
  if (data === undefined) return loading ?? <LoadingState />
  return (
    <>
      {error && (
        <div
          role="status"
          className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-lg bg-attention px-4 py-2 text-attention-foreground"
        >
          <span>
            This may be out of date.{' '}
            {error.isTooMany ? messageOf(error) : 'It could not be loaded again.'}
          </span>
          <Button type="button" variant="outline" onClick={retry}>
            Try again
          </Button>
        </div>
      )}
      {isEmpty?.(data) ? empty : children(data)}
    </>
  )
}
