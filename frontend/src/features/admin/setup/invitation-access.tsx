import { useState } from 'react'
import { DateOnly, DateTime } from '@/components/date-time'
import { ConfirmDialog } from '@/components/forms/confirm-dialog'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { tellInvited, tellSent, tellWithdrawn } from './invited'
import { useInvite, useResendInvitation, useRevokeInvitation, type Invitation } from './queries'
import { invitationStatus, PROBLEMS } from './words'

type Step = 'invite' | 'resend' | 'revoke'

/** An action that the person has chosen, and the invitation as it was then. */
export interface ChosenStep {
  step: Step
  invitation: Invitation
}

/** What happened to the invitation, or what comes next. */
export function InvitationNote({ invitation }: { invitation: Invitation }) {
  const { status, sent_at, expires_at, problem } = invitation
  switch (status) {
    case 'failed':
      return problem && PROBLEMS[problem]
    case 'pending_send':
      return 'The email goes out by itself. With many people, this can take some hours.'
    case 'sent':
      return (
        sent_at &&
        expires_at && (
          <>
            Sent <DateTime at={sent_at} />. The link works until <DateOnly at={expires_at} />.
          </>
        )
      )
    case 'expired':
      return (
        expires_at && (
          <>
            The link has not worked since <DateOnly at={expires_at} />.
          </>
        )
      )
    case 'revoked':
      return 'The old link does not work any more.'
    default:
      return null
  }
}

const BUTTONS: readonly (readonly [Step, string])[] = [
  ['invite', 'Invite'],
  ['resend', 'Send again'],
  ['revoke', 'Withdraw'],
]

interface InvitationButtonsProps {
  invitation: Invitation
  onChoose: (chosen: ChosenStep) => void
}

/** What the backend allows for one person. */
export function InvitationButtons({ invitation, onChoose }: InvitationButtonsProps) {
  const { name, allowed_actions: allowed } = invitation
  // Both send the email again, and one button is enough.
  const shown = BUTTONS.filter(
    ([step]) => allowed.includes(step) && !(step === 'invite' && allowed.includes('resend')),
  )
  return shown.map(([step, label]) => (
    <Button
      key={step}
      variant="outline"
      aria-label={`${label}: ${name}`}
      onClick={() => onChoose({ step, invitation })}
    >
      {label}
    </Button>
  ))
}

interface InvitationDialogProps {
  chosen: ChosenStep
  /** As it is now. Undefined: it is not on this screen any more. */
  latest: Invitation | undefined
  onClose: () => void
}

/** Asks before something is sent or withdrawn. */
export function InvitationDialog({ chosen, latest, onClose }: InvitationDialogProps) {
  const { step, invitation } = chosen
  const { name, email, role, user_id, invitation_id } = invitation
  const invite = useInvite()
  const resend = useResendInvitation()
  const revoke = useRevokeInvitation()
  const common = { allowed: latest?.allowed_actions.includes(step) ?? false, onClose }

  if (step === 'invite') {
    const others =
      role === 'customer'
        ? ' If they are a contact person of other customers too, they are also invited there.'
        : ''
    return (
      <ConfirmDialog
        {...common}
        title={`Invite ${name}?`}
        description={`An email with a link to sign in goes to ${email}.${others}`}
        submitLabel="Send invitation"
        action={invite}
        input={() => ({ user_ids: [user_id] })}
        onDone={({ results }) => tellInvited(results, () => name)}
      />
    )
  }
  if (step === 'resend') {
    return (
      <ConfirmDialog
        {...common}
        title={`Send the invitation of ${name} again?`}
        description={`A new email goes to ${email}. Older links stop working.`}
        submitLabel="Send again"
        action={resend}
        input={() => invitation_id!}
        onDone={() => tellSent(name)}
      />
    )
  }
  return (
    <ConfirmDialog
      {...common}
      title={`Withdraw the invitation of ${name}?`}
      description="The link in the email stops working. You can invite them again later."
      submitLabel="Withdraw"
      destructive
      action={revoke}
      input={() => invitation_id!}
      onDone={() => tellWithdrawn(name)}
    />
  )
}

/** For a page about one person. */
export function InvitationAccess({ invitation }: { invitation: Invitation }) {
  const [chosen, setChosen] = useState<ChosenStep | null>(null)
  return (
    <div className="flex flex-col items-start gap-3 rounded-lg border bg-card px-4 py-3">
      <StatusBadge {...invitationStatus(invitation.status)} />
      <p className="text-sm text-muted-foreground empty:hidden">
        <InvitationNote invitation={invitation} />
      </p>
      <div className="flex flex-wrap gap-2 empty:hidden">
        <InvitationButtons invitation={invitation} onChoose={setChosen} />
      </div>
      {chosen && (
        <InvitationDialog chosen={chosen} latest={invitation} onClose={() => setChosen(null)} />
      )}
    </div>
  )
}
