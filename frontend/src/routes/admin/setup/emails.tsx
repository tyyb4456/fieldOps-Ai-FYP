import { useState } from 'react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { DateTime } from '@/components/date-time'
import { ConfirmDialog } from '@/components/forms/confirm-dialog'
import { LoadMore } from '@/components/load-more'
import { Page } from '@/components/layout/page'
import { EmptyState, QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { complaintPath } from '@/features/admin/paths'
import { setupPath } from '@/features/admin/setup/paths'
import {
  useFailedEmails,
  useSendEmailAgain,
  type FailedEmail,
} from '@/features/admin/setup/queries'
import { EMAIL_PROBLEMS } from '@/features/admin/setup/words'
import { ROLE_NAMES } from '@/features/identity/roles'
import { useSession } from '@/features/identity/session'
import { TITLES } from '@/features/notifications/words'

/** Emails about notifications that failed. Never what they say, or to which address. */
export function Emails() {
  const query = useFailedEmails()
  const [chosen, setChosen] = useState<FailedEmail | null>(null)
  const maySend = useSession().me.permissions.includes('user:manage')
  return (
    <Page title="Failed emails" back={{ to: setupPath.home, label: 'Setup' }}>
      <p className="mb-6 text-muted-foreground">
        These emails about notifications were not sent. The people see the same news in the app.
      </p>
      <QueryState
        query={query}
        isEmpty={(emails) => emails.length === 0}
        empty={
          <EmptyState title="No failed emails">
            When an email cannot be sent, it appears here.
          </EmptyState>
        }
      >
        {(emails) => (
          <>
            <ul aria-label="Failed emails" className="divide-y rounded-2xl border bg-card">
              {emails.map((email) => (
                <Row
                  key={email.email_id}
                  email={email}
                  onSend={maySend ? () => setChosen(email) : undefined}
                />
              ))}
            </ul>
            <LoadMore query={query} label="Show more emails" />
          </>
        )}
      </QueryState>
      {chosen && (
        <SendAgainDialog
          email={chosen}
          allowed={query.data?.some(({ email_id }) => email_id === chosen.email_id) ?? false}
          onClose={() => setChosen(null)}
        />
      )}
    </Page>
  )
}

function Row({ email, onSend }: { email: FailedEmail; onSend?: () => void }) {
  const { recipient_name: name, recipient_role: role, complaint_reference: reference } = email
  return (
    <li className="flex flex-wrap items-start gap-x-3 gap-y-2 px-4 py-3 md:flex-nowrap md:items-center">
      <div className="min-w-0 flex-1">
        <p className="font-medium wrap-anywhere">{name}</p>
        <p className="text-sm wrap-anywhere">“{TITLES[email.type]}”</p>
        <p className="text-sm text-muted-foreground">
          {ROLE_NAMES[role]}
          {' · '}
          <Link
            to={complaintPath(email.complaint_id)}
            className="inline-flex min-h-11 items-center rounded-md underline underline-offset-4 outline-none focus-visible:ring-3 focus-visible:ring-ring/50 md:min-h-0"
          >
            {reference}
          </Link>
          {' · '}
          <DateTime at={email.failed_at} />
        </p>
        <p className="text-sm text-muted-foreground">{EMAIL_PROBLEMS[email.problem]}</p>
      </div>
      {onSend && (
        <Button
          variant="outline"
          className="shrink-0"
          aria-label={`Send again: ${name}, ${reference}`}
          onClick={onSend}
        >
          Send again
        </Button>
      )}
    </li>
  )
}

interface SendAgainDialogProps {
  email: FailedEmail
  allowed: boolean
  onClose: () => void
}

function SendAgainDialog({ email, allowed, onClose }: SendAgainDialogProps) {
  const name = email.recipient_name
  const twice = email.problem === 'unclear' ? ' They may get it a second time.' : ''
  return (
    <ConfirmDialog
      title={`Send the email to ${name} again?`}
      description={`It goes out only if the news still matters and ${name} still wants emails.${twice}`}
      submitLabel="Send again"
      allowed={allowed}
      action={useSendEmailAgain()}
      input={() => email.email_id}
      onDone={() => void toast.success(`We try to send the email to ${name} again.`)}
      onClose={onClose}
    />
  )
}
