import { useId, useState } from 'react'
import { useNavigate } from 'react-router'
import { z } from 'zod'
import { Field } from '@/components/forms/field'
import { FormDialog } from '@/components/forms/form-dialog'
import { Latest } from '@/components/forms/latest'
import { TextDialog } from '@/components/forms/text-dialog'
import { optionalText, requiredText, useActionForm } from '@/components/forms/use-action-form'
import { useSeenVersion } from '@/components/forms/use-seen-version'
import { Input } from '@/components/ui/input'
import type { Schemas } from '@/lib/api/client'
import { changedSince, changes, filled } from '@/lib/changes'
import { MAX_EMAIL, MAX_JOBS, MAX_NAME, MAX_PHONE, MAX_REASON, MAX_REFERENCE } from './limits'
import { setupPath } from './paths'
import { useAddTechnician, useChangeTechnician, type Technician } from './queries'
import { tellSaved } from './saved'

const person = {
  name: requiredText(MAX_NAME, 'Write a name.'),
  phone: optionalText(MAX_PHONE),
}
const work = {
  employee_ref: requiredText(MAX_REFERENCE, 'Write a reference.'),
  time_zone: optionalText(MAX_NAME),
  max_active_jobs: z
    .string()
    .refine(
      (text) => !text.trim() || (/^\d+$/.test(text.trim()) && Number(text) >= 1),
      'Write a whole number, or nothing.',
    )
    .refine((text) => Number(text) <= MAX_JOBS || !/^\d+$/.test(text.trim()), {
      message: `Use at most ${MAX_JOBS}.`,
    }),
}
const newSchema = z.object({
  ...person,
  ...work,
  email: requiredText(MAX_EMAIL, 'Write an email address.'),
})
const changeSchema = z.object({ ...person, ...work })

const JOB_LIMIT = {
  label: 'Most open jobs at the same time',
  hint: 'Empty: the limit of your organization, if there is one.',
}
const REFERENCE = {
  label: 'Employee reference',
  hint: 'A number or short name that only this person has.',
}

/** "3" → 3, an emptied field → null, and nothing when it was not changed. */
const jobLimit = (text: string | null | undefined) =>
  text === undefined ? {} : { max_active_jobs: text === null ? null : Number(text) }

/** The names that this browser knows, as a help. The server knows more of them. */
const ZONES = Intl.supportedValuesOf('timeZone')

function TimeZoneField(props: { error: string | undefined; input: React.ComponentProps<'input'> }) {
  const list = useId()
  return (
    <Field
      label="Time zone"
      hint="Work hours are on this clock. For example Asia/Karachi. Empty: the one of your organization."
      optional
      error={props.error}
    >
      {(control) => (
        <>
          <Input autoComplete="off" spellCheck={false} list={list} {...control} {...props.input} />
          <datalist id={list}>
            {ZONES.map((zone) => (
              <option key={zone} value={zone} />
            ))}
          </datalist>
        </>
      )}
    </Field>
  )
}

export function AddTechnicianDialog({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate()
  const { form, submit, error, isPending } = useActionForm({
    schema: newSchema,
    defaultValues: {
      name: '',
      email: '',
      phone: '',
      employee_ref: '',
      time_zone: '',
      max_active_jobs: '',
    },
    action: useAddTechnician(),
    input: (values) => {
      const { max_active_jobs, ...texts } = filled(values)
      return {
        ...texts,
        ...(max_active_jobs && { max_active_jobs: Number(max_active_jobs) }),
      } as Schemas['TechnicianCreate']
    },
    onDone: (result) => {
      tellSaved(result, 'The technician was added. Now add skills and work hours.')
      onClose()
      void navigate(setupPath.technician(result.id))
    },
  })
  const { errors } = form.formState
  return (
    <FormDialog
      title="Add a technician"
      description="No email is sent. Skills, regions and work hours come next."
      submitLabel="Add"
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      <Field label="Name" error={errors.name?.message}>
        {(control) => <Input autoComplete="off" {...control} {...form.register('name')} />}
      </Field>
      <Field
        label="Email"
        hint="The person signs in with it. It cannot be changed later."
        error={errors.email?.message}
      >
        {(control) => (
          <Input type="email" autoComplete="off" {...control} {...form.register('email')} />
        )}
      </Field>
      <Field label="Phone" optional error={errors.phone?.message}>
        {(control) => (
          <Input type="tel" autoComplete="off" {...control} {...form.register('phone')} />
        )}
      </Field>
      <Field {...REFERENCE} error={errors.employee_ref?.message}>
        {(control) => <Input autoComplete="off" {...control} {...form.register('employee_ref')} />}
      </Field>
      <Field {...JOB_LIMIT} optional error={errors.max_active_jobs?.message}>
        {(control) => (
          <Input inputMode="numeric" {...control} {...form.register('max_active_jobs')} />
        )}
      </Field>
      <TimeZoneField error={errors.time_zone?.message} input={form.register('time_zone')} />
    </FormDialog>
  )
}

interface DialogProps {
  /** The latest state. */
  technician: Technician
  onClose: () => void
}

const valuesOf = (technician: Technician) => ({
  name: technician.name,
  phone: technician.phone ?? '',
  employee_ref: technician.employee_ref ?? '',
  time_zone: technician.time_zone ?? '',
  max_active_jobs: technician.max_active_jobs?.toString() ?? '',
})

export function ChangeTechnicianDialog({ technician, onClose }: DialogProps) {
  const [before] = useState(() => valuesOf(technician))
  const { version, hasChanged, onError } = useSeenVersion(technician.version)
  const { form, submit, error, isPending } = useActionForm({
    schema: changeSchema,
    defaultValues: before,
    action: useChangeTechnician(technician.id),
    input: (values) => {
      const { max_active_jobs, ...texts } = changes(before, values)
      return {
        expected_version: version,
        ...texts,
        ...jobLimit(max_active_jobs),
      }
    },
    onError,
    onDone: (result) => {
      tellSaved(result, 'It was saved.')
      onClose()
    },
  })
  const { errors } = form.formState
  return (
    <FormDialog
      title={`Change ${before.name}`}
      submitLabel="Save"
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      {hasChanged && (
        <Latest
          values={changedSince(before, valuesOf(technician), {
            name: 'Name',
            phone: 'Phone',
            employee_ref: REFERENCE.label,
            max_active_jobs: JOB_LIMIT.label,
            time_zone: 'Time zone',
          })}
        />
      )}
      {technician.can_edit_person ? (
        <>
          <Field label="Name" error={errors.name?.message}>
            {(control) => <Input autoComplete="off" {...control} {...form.register('name')} />}
          </Field>
          <Field label="Phone" optional error={errors.phone?.message}>
            {(control) => (
              <Input type="tel" autoComplete="off" {...control} {...form.register('phone')} />
            )}
          </Field>
        </>
      ) : (
        <p className="rounded-lg bg-muted px-4 py-3">
          Name and phone belong to the person, so you cannot change them here.
        </p>
      )}
      <Field {...REFERENCE} error={errors.employee_ref?.message}>
        {(control) => <Input autoComplete="off" {...control} {...form.register('employee_ref')} />}
      </Field>
      <Field {...JOB_LIMIT} optional error={errors.max_active_jobs?.message}>
        {(control) => (
          <Input inputMode="numeric" {...control} {...form.register('max_active_jobs')} />
        )}
      </Field>
      <TimeZoneField error={errors.time_zone?.message} input={form.register('time_zone')} />
    </FormDialog>
  )
}

export function SwitchTechnicianDialog({ technician, onClose }: DialogProps) {
  // After it was saved, the latest state says the opposite.
  const [{ name, status }] = useState(technician)
  const isOff = status === 'inactive'
  const jobs = technician.open_work_orders
  return (
    <TextDialog
      words={{
        title: isOff ? `Switch ${name} on again?` : `Switch off ${name}?`,
        description: isOff
          ? 'They can get new jobs again.'
          : 'They get no new jobs. They can still sign in, and what they did stays.',
        label: 'Why?',
        hint: 'Saved in the audit log.',
        submitLabel: isOff ? 'Switch on' : 'Switch off',
        destructive: !isOff,
      }}
      max={MAX_REASON}
      allowed={isOff || jobs.length === 0}
      action={useChangeTechnician(technician.id)}
      input={(reason) => ({
        expected_version: technician.version,
        status: isOff ? ('active' as const) : ('inactive' as const),
        reason: reason || null,
      })}
      onDone={(result) => tellSaved(result, `${name} is switched ${isOff ? 'on' : 'off'}.`)}
      onClose={onClose}
    >
      {!isOff && jobs.length > 0 && (
        <p className="font-medium">
          {name} has open jobs: {jobs.join(', ')}
        </p>
      )}
    </TextDialog>
  )
}
