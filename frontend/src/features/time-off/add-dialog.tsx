import { useWatch } from 'react-hook-form'
import { toast } from 'sonner'
import { z } from 'zod'
import { Choice, ChoiceField, Field } from '@/components/forms/field'
import { FormDialog } from '@/components/forms/form-dialog'
import { optionalText, useActionForm } from '@/components/forms/use-action-form'
import { Input } from '@/components/ui/input'
import { NativeSelect } from '@/components/ui/native-select'
import { Textarea } from '@/components/ui/textarea'
import type { Schemas } from '@/lib/api/client'
import { momentIn, nextDay } from '@/lib/time-zone'
import { useAddTimeOff, type Whose } from './queries'
import { KINDS } from './words'

const MAX_NOTE = 1000

const always = { when: () => true }
const schema = z
  .object({
    kind: z.string(),
    length: z.string(),
    first_day: z.string().min(1, 'Choose a day.'),
    last_day: z.string().min(1, 'Choose a day.'),
    from: z.string(),
    until: z.string(),
    note: optionalText(MAX_NOTE),
  })
  .refine(({ first_day, last_day }) => !last_day || last_day >= first_day, {
    ...always,
    path: ['last_day'],
    message: 'The last day is before the first one.',
  })
  .refine(({ length, from }) => length === 'days' || from, {
    ...always,
    path: ['from'],
    message: 'Choose a time.',
  })
  .refine(({ length, until }) => length === 'days' || until, {
    ...always,
    path: ['until'],
    message: 'Choose a time.',
  })

interface AddTimeOffDialogProps {
  whose: Whose
  /** The technician's own clock. */
  zone: string
  onClose: () => void
}

export function AddTimeOffDialog({ whose, zone, onClose }: AddTimeOffDialogProps) {
  const { form, submit, error, isPending } = useActionForm({
    schema,
    defaultValues: {
      kind: 'leave',
      length: 'days',
      first_day: '',
      last_day: '',
      from: '',
      until: '',
      note: '',
    },
    action: useAddTimeOff(whose),
    input: ({ kind, length, first_day, last_day, from, until, note }) => ({
      kind: kind as Schemas['TimeOffKind'],
      note: note.trim() || null,
      // Whole days go until the midnight after the last one.
      ...(length === 'days'
        ? { starts_at: momentIn(zone, first_day), ends_at: momentIn(zone, nextDay(last_day)) }
        : {
            starts_at: momentIn(zone, first_day, from),
            ends_at: momentIn(zone, last_day, until),
          }),
    }),
    fieldNames: { starts_at: 'first_day', ends_at: 'last_day' },
    onDone: () => {
      toast.success('The time off was added.')
      onClose()
    },
  })
  const isHours = useWatch({ control: form.control, name: 'length' }) === 'hours'
  const { errors } = form.formState
  const jobs =
    whose === null
      ? 'You get no new jobs in this time. Jobs that you have already stay with you.'
      : 'No new jobs in this time. Jobs that are assigned already stay.'
  return (
    <FormDialog
      title="Add time off"
      description={`${jobs} Times are on the clock of ${zone}.`}
      submitLabel="Add"
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      <Field label="What is it?">
        {(control) => (
          <NativeSelect {...control} {...form.register('kind')}>
            {Object.entries(KINDS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </NativeSelect>
        )}
      </Field>
      <ChoiceField label="How long?">
        <Choice value="days" title="Whole days" {...form.register('length')} />
        <Choice value="hours" title="Only some hours" {...form.register('length')} />
      </ChoiceField>
      <div className="grid grid-cols-2 items-start gap-4">
        <Field label="First day" error={errors.first_day?.message}>
          {(control) => (
            <Input
              type="date"
              {...control}
              {...form.register('first_day', {
                // Most often it is only one day.
                onChange: ({ target }: { target: HTMLInputElement }) => {
                  const last = form.getValues('last_day')
                  if (!last || last < target.value) form.setValue('last_day', target.value)
                },
              })}
            />
          )}
        </Field>
        <Field label="Last day" error={errors.last_day?.message}>
          {(control) => <Input type="date" {...control} {...form.register('last_day')} />}
        </Field>
        {isHours && (
          <>
            <Field label="From" hint="On the first day" error={errors.from?.message}>
              {(control) => <Input type="time" {...control} {...form.register('from')} />}
            </Field>
            <Field label="Until" hint="On the last day" error={errors.until?.message}>
              {(control) => <Input type="time" {...control} {...form.register('until')} />}
            </Field>
          </>
        )}
      </div>
      <Field label="Note" hint="Customers never see it." optional error={errors.note?.message}>
        {(control) => <Textarea {...control} {...form.register('note')} />}
      </Field>
    </FormDialog>
  )
}
