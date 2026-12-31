import { useState } from 'react'
import { useFieldArray, useWatch } from 'react-hook-form'
import { Trash2 } from 'lucide-react'
import { z } from 'zod'
import { FormDialog } from '@/components/forms/form-dialog'
import { Latest } from '@/components/forms/latest'
import { useActionForm } from '@/components/forms/use-action-form'
import { useSeenVersion } from '@/components/forms/use-seen-version'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useSetWorkHours, type Technician } from './queries'
import { tellSaved } from './saved'
import { WEEKDAYS } from './words'
import { describeShift, endsNextDay, onDay, toRows, toShifts, type Shift } from './work-hours'

const time = z.string().min(1, 'Choose both times.')
const schema = z.object({
  shifts: z.array(z.object({ weekday: z.number(), start: time, end: time })),
})

const USUAL = { start: '09:00', end: '17:00' }

interface WorkHoursDialogProps {
  /** The latest state. */
  technician: Technician
  onClose: () => void
}

export function WorkHoursDialog({ technician, onClose }: WorkHoursDialogProps) {
  const [before] = useState(() => toShifts(technician.work_hours))
  const { version, hasChanged, onError } = useSeenVersion(technician.version)
  const { form, submit, error, isPending } = useActionForm({
    schema,
    defaultValues: { shifts: before },
    action: useSetWorkHours(technician.id),
    input: ({ shifts }) => ({ expected_version: version, work_hours: toRows(shifts) }),
    onError,
    onDone: (result) => {
      tellSaved(result, 'The work hours were saved.')
      onClose()
    },
  })
  const { fields, append, remove } = useFieldArray({ control: form.control, name: 'shifts' })
  const shifts = useWatch({ control: form.control, name: 'shifts' })
  const errors = form.formState.errors.shifts

  const add = (weekday: number) => {
    const isFirst = !shifts.some((shift) => shift.weekday === weekday)
    // Most people work the same hours as on the day before.
    const yesterday = shifts.findLast(
      (shift) => shift.weekday < weekday && shift.start && shift.end,
    )
    const { start, end } = isFirst ? (yesterday ?? USUAL) : { start: '', end: '' }
    append({ weekday, start, end })
  }

  return (
    <FormDialog
      title={`Work hours of ${technician.name}`}
      description={`On the clock of ${technician.effective_time_zone}. For a night shift, choose an end that is earlier than the start.`}
      submitLabel="Save"
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      {hasChanged && <Latest values={describeWeek(toShifts(technician.work_hours))} />}
      <ul className="divide-y">
        {WEEKDAYS.map((name, index) => {
          const weekday = index + 1
          const rows = fields
            .map((field, position) => ({ id: field.id, position, shift: shifts[position] }))
            .filter(({ shift }) => shift?.weekday === weekday)
          return (
            <li key={name} className="py-3 first:pt-0">
              <div className="flex min-h-11 items-center justify-between gap-3 md:min-h-9">
                <h3 className="font-medium">
                  {name}
                  {rows.length === 0 && (
                    <span className="font-normal text-muted-foreground"> · off</span>
                  )}
                </h3>
                <Button
                  type="button"
                  variant="outline"
                  aria-label={`Add hours on ${name}`}
                  onClick={() => add(weekday)}
                >
                  Add hours
                </Button>
              </div>
              {rows.map(({ id, position, shift }, count) => {
                const which = rows.length > 1 ? `${name}, ${count + 1}` : name
                const problem = errors?.[position]
                return (
                  <div key={id} className="mt-2">
                    <div className="flex items-center gap-2">
                      <Input
                        type="time"
                        aria-label={`${which}: from`}
                        aria-invalid={problem?.start ? true : undefined}
                        {...form.register(`shifts.${position}.start`)}
                      />
                      <span aria-hidden>–</span>
                      <Input
                        type="time"
                        aria-label={`${which}: until`}
                        aria-invalid={problem?.end ? true : undefined}
                        {...form.register(`shifts.${position}.end`)}
                      />
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        aria-label={`Remove ${which}`}
                        onClick={() => remove(position)}
                      >
                        <Trash2 aria-hidden />
                      </Button>
                    </div>
                    {shift && shift.start && shift.end && endsNextDay(shift) && (
                      <p className="mt-1 text-sm text-muted-foreground">Ends the next day</p>
                    )}
                    {problem && (
                      <p className="mt-1 text-sm font-medium text-destructive">
                        {(problem.start ?? problem.end)?.message}
                      </p>
                    )}
                  </div>
                )
              })}
            </li>
          )
        })}
      </ul>
    </FormDialog>
  )
}

const describeWeek = (shifts: Shift[]) =>
  WEEKDAYS.map((label, index) => ({
    label,
    value:
      onDay(shifts, index + 1)
        .map(describeShift)
        .join(', ') || 'off',
  }))

/** Every day of the week, also those without work. */
export function Week({ technician }: { technician: Technician }) {
  return (
    <dl className="divide-y rounded-2xl border bg-card">
      {describeWeek(toShifts(technician.work_hours)).map(({ label, value }) => (
        <div key={label} className="grid grid-cols-[6.5rem_1fr] gap-x-4 px-4 py-2">
          <dt className="text-muted-foreground">{label}</dt>
          <dd className={value === 'off' ? 'text-muted-foreground' : 'font-medium tabular-nums'}>
            {value}
          </dd>
        </div>
      ))}
    </dl>
  )
}
