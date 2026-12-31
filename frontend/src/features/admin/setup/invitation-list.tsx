import { Link } from 'react-router'
import { StatusBadge } from '@/components/status-badge'
import { ROLE_NAMES } from '@/features/identity/roles'
import { InvitationButtons, InvitationNote, type ChosenStep } from './invitation-access'
import { setupPath } from './paths'
import type { Invitation } from './queries'
import { invitationStatus } from './words'

/** The page where this person was added. Admins have none. */
function homeOf({ technician_id, customer_account_id }: Invitation) {
  if (technician_id) return setupPath.technician(technician_id)
  if (customer_account_id) return setupPath.customer(customer_account_id)
  return null
}

function Name({ invitation }: { invitation: Invitation }) {
  const to = homeOf(invitation)
  if (!to) return <span className="font-medium wrap-anywhere">{invitation.name}</span>
  return (
    <Link
      to={to}
      className="inline-flex min-h-11 items-center rounded-md font-medium wrap-anywhere underline-offset-4 outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50 md:min-h-0"
    >
      {invitation.name}
    </Link>
  )
}

interface InvitationListProps {
  invitations: Invitation[]
  /** The people that are marked, by user. Without `onMark`, nobody can be marked. */
  marked: ReadonlySet<string>
  onMark?: (userId: string, isMarked: boolean) => void
  onChoose: (chosen: ChosenStep) => void
}

export function InvitationList({ invitations, marked, onMark, onChoose }: InvitationListProps) {
  return (
    <ul aria-label="Invitations" className="divide-y rounded-2xl border bg-card">
      {invitations.map((invitation) => {
        const { id, user_id, name, email, role, customer_name, status } = invitation
        const canInvite = invitation.allowed_actions.includes('invite')
        return (
          <li
            key={id}
            className="flex flex-wrap items-start gap-x-3 gap-y-2 px-4 py-3 md:flex-nowrap md:items-center"
          >
            {onMark && (
              // Keeps its place, so that all names start at the same point.
              <span className="flex size-11 shrink-0 items-center justify-center md:size-9">
                {canInvite && (
                  <label className="flex size-full cursor-pointer items-center justify-center">
                    <input
                      type="checkbox"
                      aria-label={`Select ${name}${customer_name ? `, ${customer_name}` : ''}`}
                      className="size-5 accent-primary outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
                      checked={marked.has(user_id)}
                      onChange={({ target }) => onMark(user_id, target.checked)}
                    />
                  </label>
                )}
              </span>
            )}
            <div className="min-w-0 flex-1">
              <p className="flex flex-wrap items-center gap-x-2">
                <Name invitation={invitation} />
                <StatusBadge {...invitationStatus(status)} />
              </p>
              <p className="text-sm wrap-anywhere text-muted-foreground">
                {[ROLE_NAMES[role], customer_name, email].filter(Boolean).join(' · ')}
              </p>
              <p className="text-sm text-muted-foreground empty:hidden">
                <InvitationNote invitation={invitation} />
              </p>
            </div>
            <div
              className={`flex shrink-0 flex-wrap gap-2 empty:hidden max-md:w-full ${onMark ? 'max-md:pl-14' : ''}`}
            >
              <InvitationButtons invitation={invitation} onChoose={onChoose} />
            </div>
          </li>
        )
      })}
    </ul>
  )
}
