import { useEffect, useMemo, type ReactNode } from 'react'
import { SignOutButton } from '@clerk/react'
import { LoadingPage, Notice } from '@/components/layout/notice'
import { Button } from '@/components/ui/button'
import { roleNames } from '@/features/identity/roles'
import { SessionContext } from '@/features/identity/session'
import { useMe, type Me, type Role } from '@/features/identity/use-me'
import type { ApiError } from '@/lib/api/errors'

interface SessionGateProps {
  organizationId: string | null
  /** Null forgets the choice. */
  onChoose: (organizationId: string | null) => void
  onSwitch: (organizationId: string) => void
  lastArea: Role | null
  rememberArea: (area: Role) => void
  children: ReactNode
}

/** Asks the backend who this is. Below it, the person, organization and roles are known. */
export function SessionGate({
  organizationId,
  onChoose,
  onSwitch,
  lastArea,
  rememberArea,
  children,
}: SessionGateProps) {
  const query = useMe()
  const { data: me, error } = query
  const organization = me?.organizations.find(({ id }) => id === me.active_organization_id)

  // The organization of the last visit may be gone. Then they choose again.
  const choiceIsGone = organizationId !== null && error?.code === 'ORGANIZATION_ACCESS_DENIED'
  useEffect(() => {
    if (choiceIsGone) onChoose(null)
  }, [choiceIsGone, onChoose])

  const session = useMemo(
    () =>
      me && organization
        ? { me, organization, switchOrganization: onSwitch, lastArea, rememberArea }
        : null,
    [me, organization, onSwitch, lastArea, rememberArea],
  )

  if (choiceIsGone) return <LoadingPage />
  // A short interruption does not close what the person is working on. A refusal does.
  if (error && (!me || !error.isTemporary)) {
    return <Refused error={error} onRetry={() => void query.refetch()} />
  }
  if (!me) return <LoadingPage />
  if (!session) return <ChooseOrganization me={me} onChoose={onChoose} />
  if (me.roles.length === 0) return <NoRole organization={session.organization.name} />
  return <SessionContext value={session}>{children}</SessionContext>
}

function ChooseOrganization({ me, onChoose }: { me: Me; onChoose: (id: string) => void }) {
  return (
    <main className="mx-auto flex min-h-svh max-w-md flex-col justify-center gap-4 p-4">
      <title>Choose an organization – FieldOps AI</title>
      <h1 className="text-2xl font-semibold tracking-tight">Choose an organization</h1>
      <p className="text-muted-foreground">
        You belong to several. You can switch later on your profile page.
      </p>
      <ul className="flex flex-col gap-2">
        {me.organizations.map(({ id, name, roles }) => (
          <li key={id}>
            <Button
              variant="outline"
              className="h-auto min-h-14 w-full flex-col items-start gap-0 py-2 whitespace-normal"
              onClick={() => onChoose(id)}
            >
              <span className="text-left break-words">{name}</span>
              <span className="font-normal text-muted-foreground">{roleNames(roles)}</span>
            </Button>
          </li>
        ))}
      </ul>
      <SignOut />
    </main>
  )
}

function NoRole({ organization }: { organization: string }) {
  return (
    <Notice title="You have no role yet">
      <p>
        You belong to {organization}, but without a role there is nothing to show. Ask your
        administrator.
      </p>
      <SignOut />
    </Notice>
  )
}

const SignOut = () => (
  <SignOutButton>
    <Button variant="outline">Sign out</Button>
  </SignOutButton>
)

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
        <SignOut />
      </div>
      {error.requestId && <p className="text-xs">Reference: {error.requestId}</p>}
    </Notice>
  )
}
