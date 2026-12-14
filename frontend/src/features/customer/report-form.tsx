import { useState } from 'react'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { Choice, ChoiceField, Field } from '@/components/forms/field'
import { FormError } from '@/components/forms/form-error'
import { useActionForm } from '@/components/forms/use-action-form'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import type { Complaint } from '@/features/complaints/queries'
import { useSession } from '@/features/identity/session'
import { AssetPicker } from './asset-picker'
import { complaintPath } from './paths'
import { DuplicatePrompt } from './duplicate-prompt'
import { useReportProblem, useSimilar, type Similar } from './queries'
import { emptyReport, NOT_LISTED, reportSchema, toComplaint } from './report'

type Earlier = Pick<Complaint, 'complaint_id' | 'display_reference'>

/** `followUpOf`: a finished complaint that this one goes on with. */
export function ReportForm({ followUpOf }: { followUpOf: Complaint | null }) {
  const navigate = useNavigate()
  const { me } = useSession()
  const accounts = me.customer_accounts
  const [earlier, setEarlier] = useState<Earlier | null>(followUpOf)
  const [refused, setRefused] = useState<Similar[] | null>(null)

  const { form, submit, error, isPending } = useActionForm({
    schema: reportSchema(accounts.length),
    defaultValues: emptyReport(followUpOf),
    action: useReportProblem(),
    input: (report) => toComplaint(report, earlier?.complaint_id ?? null),
    fieldNames: { symptoms: 'error_code' },
    onError: ({ code, details }) => {
      if (code !== 'POSSIBLE_DUPLICATE') return false
      setRefused(details.candidates ?? [])
      return true
    },
    onDone: ({ complaint_id, display_reference }) => {
      toast.success(`Your report was sent as ${display_reference}.`)
      void navigate(complaintPath(complaint_id), { replace: true })
    },
  })
  const { errors } = form.formState
  const assetId = form.watch('asset_id')
  const isDifferent = form.watch('confirm_not_duplicate')

  const similar = useSimilar(assetId && assetId !== NOT_LISTED ? assetId : null)
  // After a refusal everything was loaded again, so the query is at least as new. While the
  // report is being sent, the list would already have the new complaint itself.
  const candidates = (similar.data ?? refused ?? []).filter(
    ({ complaint_id }) => !isPending && !isDifferent && complaint_id !== earlier?.complaint_id,
  )

  return (
    <form noValidate onSubmit={submit} className="flex flex-col gap-8">
      {earlier && (
        <p className="rounded-lg bg-muted px-4 py-3">
          This goes on with <strong>{earlier.display_reference}</strong>. Our team will see both.
        </p>
      )}
      <AssetPicker
        control={form.control}
        first={followUpOf?.asset ?? null}
        onChange={() => {
          // The answers were about the other equipment.
          form.setValue('confirm_not_duplicate', false)
          setRefused(null)
          setEarlier(followUpOf)
        }}
      />
      {assetId === NOT_LISTED && accounts.length > 1 && (
        <ChoiceField label="Who is this for?" error={errors.customer_account_id?.message}>
          {accounts.map(({ id, name }) => (
            <Choice key={id} value={id} title={name} {...form.register('customer_account_id')} />
          ))}
        </ChoiceField>
      )}
      <DuplicatePrompt
        candidates={candidates}
        refused={refused !== null}
        description={form.watch('description')}
        isPending={isPending}
        onFollowUp={(complaint) => {
          setEarlier(complaint)
          setRefused(null)
        }}
        onDifferent={() => {
          form.setValue('confirm_not_duplicate', true)
          if (refused) void submit()
          setRefused(null)
        }}
      />
      <Field
        label="What is wrong?"
        hint="What happens, where, and since when?"
        error={errors.description?.message}
      >
        {(control) => <Textarea rows={5} {...control} {...form.register('description')} />}
      </Field>
      <ChoiceField label="How bad is it?" error={errors.severity?.message}>
        {SEVERITY_CHOICES.map(({ value, title, detail }) => (
          <Choice
            key={value}
            value={value}
            title={title}
            detail={detail}
            {...form.register('severity')}
          />
        ))}
      </ChoiceField>
      <Field
        label="Error code"
        optional
        hint="If the equipment shows a code or a message."
        error={errors.error_code?.message}
      >
        {(control) => (
          <Input
            autoComplete="off"
            className="max-w-sm"
            {...control}
            {...form.register('error_code')}
          />
        )}
      </Field>
      <FormError>{error}</FormError>
      <Button type="submit" size="lg" className="sm:self-start" disabled={isPending}>
        {isPending ? 'Sending…' : 'Send report'}
      </Button>
    </form>
  )
}

const SEVERITY_CHOICES = [
  {
    value: 'safety_risk',
    title: 'Safety risk',
    detail: 'Somebody could get hurt. In an emergency, call the emergency services first.',
  },
  { value: 'not_working', title: 'Not working', detail: 'It does nothing, or cannot be used.' },
  { value: 'partly_working', title: 'Partly working', detail: 'It runs, but not as it should.' },
  { value: 'minor', title: 'Small problem', detail: 'It works, and this can wait.' },
  { value: '', title: 'I am not sure', detail: undefined },
] as const
