import { useState } from 'react'
import { useWatch } from 'react-hook-form'
import { toast } from 'sonner'
import { Choice, ChoiceField, Field } from '@/components/forms/field'
import { FormDialog } from '@/components/forms/form-dialog'
import { useActionForm } from '@/components/forms/use-action-form'
import { Textarea } from '@/components/ui/textarea'
import { FilePicker } from '@/features/files/file-picker'
import { useUploads, waitFor } from '@/features/files/use-uploads'
import type { Question } from '@/features/questions/use-answer'
import type { WorkOrder } from '@/features/work-orders/queries'
import { useSendReport } from './queries'
import { hasRecorded, reportSchema, startValues, toReport } from './report-values'

interface ReportDialogProps {
  /** The latest state, also after a conflict: its version is sent. */
  job: WorkOrder
  /** Why the report came back. */
  question?: Question
  allowed: boolean
  onClose: () => void
}

const LINES = 'One entry per line.'

export function ReportDialog({ job, question, allowed, onClose }: ReportDialogProps) {
  // As it was when the person opened it.
  const [last] = useState(() => job.reports.at(-1))
  const [start] = useState(() => job.report_start)
  const [target] = useState(() => ({ workOrderId: job.work_order_id }))
  const uploads = useUploads({ target, draft: true })
  const { form, submit, error, isPending } = useActionForm({
    schema: reportSchema,
    defaultValues: startValues(start),
    action: useSendReport(job.work_order_id),
    input: (values) => ({
      ...toReport(values),
      expected_version: job.version,
      evidence_ids: uploads.ids,
    }),
    // "work_performed.3" is a line of that field.
    fieldNames: {
      work_performed: 'work_performed',
      observations: 'observations',
      parts_used: 'parts_used',
    },
    onDone: () => {
      toast.success('Your report was sent. Our team checks it.')
      onClose()
    },
  })
  const outcome = useWatch({ control: form.control, name: 'outcome' })
  const { errors } = form.formState
  const reference = job.display_reference
  return (
    <FormDialog
      title={last ? `Change the report for ${reference}` : `Report for ${reference}`}
      description={
        question ? (
          <span className="whitespace-pre-wrap">{question.prompt}</span>
        ) : (
          hasRecorded(start) &&
          'It starts with what is there already. Read it, and change what is not right.'
        )
      }
      submitLabel="Send report"
      allowed={allowed}
      error={error}
      wait={waitFor(uploads)}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      <ChoiceField label="Is the problem fixed?" error={errors.outcome?.message}>
        <Choice value="fixed" title="Yes, it is fixed" {...form.register('outcome')} />
        <Choice value="not_fixed" title="No, not fixed" {...form.register('outcome')} />
      </ChoiceField>
      {outcome === 'not_fixed' && (
        <Field
          label="Why is it not fixed?"
          hint="Our team decides with this what happens next."
          error={errors.outcome_explanation?.message}
        >
          {(control) => <Textarea {...control} {...form.register('outcome_explanation')} />}
        </Field>
      )}
      <Field label="What did you do?" hint={LINES} error={errors.work_performed?.message}>
        {(control) => <Textarea {...control} {...form.register('work_performed')} />}
      </Field>
      <Field label="What did you see?" hint={LINES} error={errors.observations?.message}>
        {(control) => <Textarea {...control} {...form.register('observations')} />}
      </Field>
      <Field
        label="Which parts did you use?"
        hint={LINES}
        optional
        error={errors.parts_used?.message}
      >
        {(control) => <Textarea {...control} {...form.register('parts_used')} />}
      </Field>
      <Field label="Anything else?" optional error={errors.technician_notes?.message}>
        {(control) => <Textarea {...control} {...form.register('technician_notes')} />}
      </Field>
      <FilePicker uploads={uploads} label="Photos and files of the work" />
    </FormDialog>
  )
}
