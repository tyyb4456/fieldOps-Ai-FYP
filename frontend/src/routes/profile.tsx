import type { ReactNode } from 'react'
import { SignOutButton } from '@clerk/react'
import { Page } from '@/components/layout/page'
import { Button } from '@/components/ui/button'
import { EmailSwitch } from '@/features/identity/email-switch'
import { roleNames } from '@/features/identity/roles'
import { useSession } from '@/features/identity/session'

/** The children are what only one area has. */
export function ProfileRoute({ children }: { children?: ReactNode }) {
  const { me, organization, switchOrganization } = useSession()
  const others = me.organizations.filter(({ id }) => id !== organization.id)
  const facts = [
    ['Name', me.user.display_name],
    ['Email', me.user.email],
    ['Organization', organization.name],
    [me.roles.length > 1 ? 'Roles' : 'Role', roleNames(me.roles)],
    ['Customer account', me.customer_accounts.map(({ name }) => name).join(', ')],
  ].filter(([, value]) => value)

  return (
    <Page title="Profile">
      <dl className="divide-y rounded-2xl border bg-card">
        {facts.map(([label, value]) => (
          <div key={label} className="grid gap-x-6 gap-y-1 px-4 py-3 sm:grid-cols-[10rem_1fr]">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="min-w-0 font-medium wrap-anywhere">{value}</dd>
          </div>
        ))}
      </dl>

      <div className="mt-8">
        <EmailSwitch />
      </div>

      {children && <div className="mt-8">{children}</div>}

      {others.length > 0 && (
        <section aria-labelledby="other-organizations" className="mt-8">
          <h2 id="other-organizations" className="mb-3 text-lg font-semibold">
            Switch organization
          </h2>
          <ul className="flex flex-col gap-2">
            {others.map(({ id, name, roles }) => (
              <li key={id}>
                <Button
                  variant="outline"
                  className="h-auto min-h-14 w-full flex-col items-start gap-0 py-2 whitespace-normal"
                  onClick={() => switchOrganization(id)}
                >
                  <span className="text-left wrap-anywhere">{name}</span>
                  <span className="font-normal text-muted-foreground">{roleNames(roles)}</span>
                </Button>
              </li>
            ))}
          </ul>
        </section>
      )}

      <div className="mt-8">
        <SignOutButton>
          <Button variant="outline">Sign out</Button>
        </SignOutButton>
      </div>
    </Page>
  )
}
