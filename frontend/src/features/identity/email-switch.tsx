import { FormError } from '@/components/forms/form-error'
import { Section } from '@/components/section'
import { useApi } from '@/lib/api/api-context'
import { send } from '@/lib/api/client'
import { messageOf } from '@/lib/api/errors'
import { useAction } from '@/lib/query/use-action'
import { useSession } from './session'

/** For all roles and organizations of the person. */
export function EmailSwitch() {
  const api = useApi()
  const { me } = useSession()
  const change = useAction((enabled: boolean) =>
    send(api.PUT('/api/v1/me/email-notifications', { body: { enabled } })),
  )
  // Until the profile is loaded again, it shows what the person chose.
  const isOn = change.isPending ? change.variables : me.user.emails_enabled
  return (
    <Section title="Emails">
      <label className="flex min-h-11 cursor-pointer items-start gap-3 rounded-lg border bg-card px-4 py-3">
        <input
          type="checkbox"
          role="switch"
          aria-labelledby="email-switch-name"
          aria-describedby="email-switch-help"
          className="mt-0.5 size-5 shrink-0 accent-primary outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
          checked={isOn}
          onChange={({ target }) => {
            if (!change.isPending) change.mutate(target.checked)
          }}
        />
        <span>
          <span id="email-switch-name" className="font-medium">
            Send me emails
          </span>
          <span id="email-switch-help" className="block text-sm text-muted-foreground">
            Only about the most important news. The list in the app always has everything.
          </span>
        </span>
      </label>
      {change.error && (
        <div className="mt-3">
          <FormError>{messageOf(change.error)}</FormError>
        </div>
      )}
    </Section>
  )
}
