import { useWatch } from 'react-hook-form'
import { toast } from 'sonner'
import { z } from 'zod'
import { Choice, ChoiceField, Field } from '@/components/forms/field'
import { FormDialog } from '@/components/forms/form-dialog'
import { optionalText, requiredText, useActionForm } from '@/components/forms/use-action-form'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import type { WorkOrder } from '@/features/work-orders/queries'
import type { Schemas } from '@/lib/api/client'
import { useAddUpdate } from './queries'

const MAX_DESCRIPTION = 4000
const MAX_UNIT = 20
const MAX_DIGITS = 30

const TYPES: [value: Schemas['WorkUpdateType'], title: string][] = [
  ['observation', 'Something I saw'],
  ['measurement', 'A measurement'],
  ['work_performed', 'Something I did'],
  ['note', 'A note'],
]

/** Many people write "2,5". It stays text, so "2.50" keeps its last digit. */
const toNumber = (text: string) => text.trim().replace(',', '.')
const isNumber = (text: string) => text.length <= MAX_DIGITS && /^-?\d+(\.\d+)?$/.test(text)

const ofMeasurement = { when: () => true }

const schema = z
  .object({
    type: z.string(),
    description: requiredText(MAX_DESCRIPTION, 'Write something first.'),
    value: z.string(),
    unit: optionalText(MAX_UNIT),
  })
  .refine(({ type, value }) => type !== 'measurement' || isNumber(toNumber(value)), {
    ...ofMeasurement,
    path: ['value'],
    message: 'Write a number, for example 2.5.',
  })
  .refine(({ type, unit }) => type !== 'measurement' || unit.trim().length > 0, {
    ...ofMeasurement,
    path: ['unit'],
    message: 'Write the unit, for example bar.',
  })

interface UpdateDialogProps {
  job: Pick<WorkOrder, 'work_order_id' | 'display_reference'>
  allowed: boolean
  onClose: () => void
}

export function UpdateDialog({ job, allowed, onClose }: UpdateDialogProps) {
  const { form, submit, error, isPending } = useActionForm({
    schema,
    defaultValues: { type: 'observation', description: '', value: '', unit: '' },
    action: useAddUpdate(job.work_order_id),
    input: ({ type, description, value, unit }) => ({
      observation_type: type as Schemas['WorkUpdateType'],
      description: description.trim(),
      ...(type === 'measurement' && { value: toNumber(value), unit: unit.trim() }),
    }),
    onDone: () => {
      toast.success('Your update was saved.')
      onClose()
    },
  })
  const isMeasurement = useWatch({ control: form.control, name: 'type' }) === 'measurement'
  const { errors } = form.formState
  return (
    <FormDialog
      title={`Add an update to ${job.display_reference}`}
      description="Our team can read it, and customers cannot. It cannot be changed later."
      submitLabel="Save update"
      allowed={allowed}
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      <ChoiceField label="What is it?">
        {TYPES.map(([value, title]) => (
          <Choice key={value} value={value} title={title} {...form.register('type')} />
        ))}
      </ChoiceField>
      <Field
        label={isMeasurement ? 'What did you measure?' : 'Describe it'}
        error={errors.description?.message}
      >
        {(control) => <Textarea {...control} {...form.register('description')} />}
      </Field>
      {isMeasurement && (
        <div className="grid grid-cols-2 items-start gap-4">
          <Field label="Value" error={errors.value?.message}>
            {(control) => <Input inputMode="decimal" {...control} {...form.register('value')} />}
          </Field>
          <Field label="Unit" error={errors.unit?.message}>
            {(control) => <Input {...control} {...form.register('unit')} />}
          </Field>
        </div>
      )}
    </FormDialog>
  )
}
