import { toast } from 'sonner'
import { z } from 'zod'
import { Attention } from '@/components/attention'
import { Choice, ChoiceField, Field } from '@/components/forms/field'
import { FormDialog } from '@/components/forms/form-dialog'
import { requiredText, useActionForm } from '@/components/forms/use-action-form'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import type { WorkOrder } from '@/features/work-orders/queries'
import { BlockerText } from '@/features/work-orders/report'
import { BLOCKER_REASONS } from '@/features/work-orders/words'
import type { Schemas } from '@/lib/api/client'
import { messageOf } from '@/lib/api/errors'
import { useEndBlocker, useReportBlocker } from './queries'
import type { JobDialog } from './questions'

const MAX_BLOCKER = 1000

interface BlockerProps {
  job: WorkOrder
  onOpen: (dialog: JobDialog) => void
}

/** What is in the way, or the button to say so. The job keeps its status. */
export function Blocker({ job, onOpen }: BlockerProps) {
  const end = useEndBlocker(job.work_order_id)
  const { blocker, allowed_actions } = job
  if (!blocker) {
    return (
      allowed_actions.includes('report_blocker') && (
        <Button variant="outline" onClick={() => onOpen({ kind: 'blocker' })}>
          I cannot go on
        </Button>
      )
    )
  }
  const goOn = () =>
    end.mutate(blocker.blocker_id, {
      onSuccess: () => {
        toast.success('Our team sees that you can go on.')
        document.getElementById('content')?.focus()
      },
      // As a toast: after a conflict this button may be gone.
      onError: (error) => void toast.error(messageOf(error)),
    })
  return (
    <Attention title="You cannot go on">
      <BlockerText blocker={blocker} />
      <p>Our team sees this. You can still write down what you do.</p>
      {allowed_actions.includes('end_blocker') && (
        <Button variant="outline" disabled={end.isPending} onClick={goOn}>
          {end.isPending ? 'Sending…' : 'I can go on'}
        </Button>
      )}
    </Attention>
  )
}

const schema = z.object({
  // Without a choice, the browser has no value at all.
  reason: z.string('Choose an answer.').min(1, 'Choose an answer.'),
  description: requiredText(MAX_BLOCKER, 'Write what is in the way.'),
})

interface BlockerDialogProps {
  job: Pick<WorkOrder, 'work_order_id' | 'display_reference'>
  allowed: boolean
  onClose: () => void
}

export function BlockerDialog({ job, allowed, onClose }: BlockerDialogProps) {
  const { form, submit, error, isPending } = useActionForm({
    schema,
    defaultValues: { reason: '', description: '' },
    action: useReportBlocker(job.work_order_id),
    input: ({ reason, description }) => ({
      reason: reason as Schemas['BlockerReason'],
      description: description.trim(),
    }),
    onDone: () => {
      toast.success('Our team sees now that you cannot go on.')
      onClose()
    },
  })
  const { errors } = form.formState
  return (
    <FormDialog
      title={`I cannot go on with ${job.display_reference}`}
      description="Our team can read it, and customers cannot. You keep the job."
      submitLabel="Tell our team"
      allowed={allowed}
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      <ChoiceField label="What is in the way?" error={errors.reason?.message}>
        {Object.entries(BLOCKER_REASONS).map(([value, title]) => (
          <Choice key={value} value={value} title={title} {...form.register('reason')} />
        ))}
      </ChoiceField>
      <Field
        label="Describe it"
        hint="What do you need, so that you can go on?"
        error={errors.description?.message}
      >
        {(control) => <Textarea {...control} {...form.register('description')} />}
      </Field>
    </FormDialog>
  )
}
