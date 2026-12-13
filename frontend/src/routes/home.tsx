import { useState } from 'react'
import { SignOutButton, UserButton } from '@clerk/react'
import { LoadingPage, Notice } from '@/components/layout/notice'
import { Button } from '@/components/ui/button'
import { useMe, type Me, type Role } from '@/features/identity/use-me'
import type { ApiError } from '@/lib/api/client'

const ROLE_NAMES: Record<Role, string> = {
  admin: 'Admin',
  technician: 'Technician',
  customer: 'Customer',
}

const roleNames = (roles: Role[]) => roles.map((role) => ROLE_NAMES[role]).join(', ')

/** Phase 4 replaces this with the role-aware shells (Doc 10 §6). */
export function HomeRoute() {
  const [organizationId, setOrganizationId] = useState<string | null>(null)
  const me = useMe(organizationId)

  if (me.isPending) return <LoadingPage />
  if (me.isError) return <Refused error={me.error} onRetry={() => void me.refetch()} />
  return <Profile me={me.data} onChoose={setOrganizationId} />
}

function Profile({ me, onChoose }: { me: Me; onChoose: (id: string) => void }) {
  const active = me.organizations.find(({ id }) => id === me.active_organization_id)
  return (
    <div className="mx-auto flex min-h-svh max-w-xl flex-col gap-8 p-6">
      <header className="flex items-center justify-between">
        <p className="font-semibold">FieldOps AI</p>
        <UserButton />
      </header>
      <main className="flex flex-col gap-6">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight break-words">
            {me.user.display_name}
          </h1>
          <p className="break-all text-muted-foreground">{me.user.email}</p>
        </div>

        {active ? (
          <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2">
            <dt className="text-muted-foreground">Organization</dt>
            <dd className="break-words">{active.name}</dd>
            <dt className="text-muted-foreground">Role</dt>
            <dd>{roleNames(me.roles)}</dd>
            {me.customer_accounts.length > 0 && (
              <>
                <dt className="text-muted-foreground">Customer account</dt>
                <dd className="break-words">
                  {me.customer_accounts.map(({ name }) => name).join(', ')}
                </dd>
              </>
            )}
          </dl>
        ) : (
          <p>Choose the organization you want to work in.</p>
        )}

        {me.organizations.length > 1 && (
          <section aria-labelledby="organizations" className="flex flex-col gap-2">
            <h2 id="organizations" className="text-sm font-medium">
              Your organizations
            </h2>
            {me.organizations.map(({ id, name, roles }) => (
              <Button
                key={id}
                variant="outline"
                className="h-auto justify-between gap-4 py-2 whitespace-normal"
                aria-pressed={id === active?.id}
                onClick={() => onChoose(id)}
              >
                <span className="text-left break-words">{name}</span>
                <span className="text-muted-foreground">{roleNames(roles)}</span>
              </Button>
            ))}
          </section>
        )}
      </main>
    </div>
  )
}

const REFUSALS: Record<string, { title: string; text: string }> = {
  ACCOUNT_NOT_PROVISIONED: {
    title: 'Your account is not set up yet',
    text: 'You are signed in, but no open invitation was found for your email address. Ask your administrator to invite you, or sign in with the address that was invited.',
  },
  ACCOUNT_DISABLED: {
    title: 'Your account is switched off',
    text: 'Ask your administrator if you think this is a mistake.',
  },
  ORGANIZATION_ACCESS_DENIED: {
    title: 'You have no access to an organization',
    text: 'Your access was removed, or it is not active. Ask your administrator.',
  },
  AUTHENTICATION_REQUIRED: {
    title: 'Your session could not be confirmed',
    text: 'Sign out and sign in again.',
  },
}

function Refused({ error, onRetry }: { error: ApiError; onRetry: () => void }) {
  const refusal = REFUSALS[error.code] ?? {
    title: 'Your profile could not be loaded',
    text: 'This is a problem on our side or with the connection. Try again in a moment.',
  }
  return (
    <Notice title={refusal.title} alert>
      <p>{refusal.text}</p>
      <div className="flex flex-wrap justify-center gap-2">
        <Button onClick={onRetry}>Try again</Button>
        <SignOutButton>
          <Button variant="outline">Sign out</Button>
        </SignOutButton>
      </div>
      {error.requestId && <p className="text-xs">Reference: {error.requestId}</p>}
    </Notice>
  )
}
