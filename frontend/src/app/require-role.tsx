import { useEffect } from 'react'
import { Link } from 'react-router'
import { Notice } from '@/components/layout/notice'
import { Button } from '@/components/ui/button'
import { ROLE_NAMES } from '@/features/identity/roles'
import { useSession } from '@/features/identity/session'
import type { Role } from '@/features/identity/use-me'
import { AppShell } from './layouts/app-shell'

/** Only so that nobody lands on a page that is of no use to them. The backend decides. */
export function RequireRole({ role }: { role: Role }) {
  const { me, rememberArea } = useSession()
  const allowed = me.roles.includes(role)

  useEffect(() => {
    if (allowed) rememberArea(role)
  }, [allowed, role, rememberArea])

  if (allowed) return <AppShell area={role} />
  return (
    <Notice title="This page is not for you">
      <p>
        It is for people with the role “{ROLE_NAMES[role]}”. If you need it, ask your administrator.
      </p>
      <Button asChild>
        <Link to="/">Go to your home</Link>
      </Button>
    </Notice>
  )
}
