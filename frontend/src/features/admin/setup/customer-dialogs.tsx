import { useState } from 'react'
import type { UseFormReturn } from 'react-hook-form'
import { useNavigate } from 'react-router'
import { z } from 'zod'
import { Field } from '@/components/forms/field'
import { FormDialog } from '@/components/forms/form-dialog'
import { Latest } from '@/components/forms/latest'
import { TextDialog } from '@/components/forms/text-dialog'
import { optionalText, requiredText, useActionForm } from '@/components/forms/use-action-form'
import { useSeenVersion } from '@/components/forms/use-seen-version'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import type { Schemas } from '@/lib/api/client'
import { changedSince, changes, filled } from '@/lib/changes'
import { MAX_ADDRESS, MAX_EMAIL, MAX_NAME, MAX_PHONE, MAX_REASON, MAX_REFERENCE } from './limits'
import { setupPath } from './paths'
import {
  useAddContact,
  useAddCustomer,
  useChangeContact,
  useChangeCustomer,
  type Contact,
  type Customer,
} from './queries'
import { tellSaved } from './saved'

const schema = z.object({
  name: requiredText(MAX_NAME, 'Write a name.'),
  account_ref: requiredText(MAX_REFERENCE, 'Write a reference.'),
  contact_email: optionalText(MAX_EMAIL),
  contact_phone: optionalText(MAX_PHONE),
  address: optionalText(MAX_ADDRESS),
})
type Values = z.infer<typeof schema>

const LABELS: Record<keyof Values, string> = {
  name: 'Name',
  account_ref: 'Account reference',
  contact_email: 'Email',
  contact_phone: 'Phone',
  address: 'Address',
}

function CustomerFields({ form }: { form: UseFormReturn<Values> }) {
  const { errors } = form.formState
  return (
    <>
      <Field label={LABELS.name} error={errors.name?.message}>
        {(control) => <Input autoComplete="off" {...control} {...form.register('name')} />}
      </Field>
      <Field
        label={LABELS.account_ref}
        hint="A number or short name that only this customer has."
        error={errors.account_ref?.message}
      >
        {(control) => <Input autoComplete="off" {...control} {...form.register('account_ref')} />}
      </Field>
      <Field
        label={LABELS.contact_email}
        hint="Only for your information. People who sign in are added as contact people."
        optional
        error={errors.contact_email?.message}
      >
        {(control) => (
          <Input type="email" autoComplete="off" {...control} {...form.register('contact_email')} />
        )}
      </Field>
      <Field label={LABELS.contact_phone} optional error={errors.contact_phone?.message}>
        {(control) => (
          <Input type="tel" autoComplete="off" {...control} {...form.register('contact_phone')} />
        )}
      </Field>
      <Field label={LABELS.address} optional error={errors.address?.message}>
        {(control) => <Textarea {...control} {...form.register('address')} />}
      </Field>
    </>
  )
}

export function AddCustomerDialog({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate()
  const { form, submit, error, isPending } = useActionForm({
    schema,
    defaultValues: {
      name: '',
      account_ref: '',
      contact_email: '',
      contact_phone: '',
      address: '',
    },
    action: useAddCustomer(),
    input: (values) => filled(values) as Schemas['CustomerCreate'],
    onDone: (result) => {
      tellSaved(result, 'The customer was added. Now add contact people and equipment.')
      onClose()
      void navigate(setupPath.customer(result.id))
    },
  })
  return (
    <FormDialog
      title="Add a customer"
      submitLabel="Add"
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      <CustomerFields form={form} />
    </FormDialog>
  )
}

interface CustomerDialogProps {
  /** The latest state. */
  customer: Customer
  onClose: () => void
}

const valuesOf = (customer: Customer): Values => ({
  name: customer.name,
  account_ref: customer.account_ref ?? '',
  contact_email: customer.contact_email ?? '',
  contact_phone: customer.contact_phone ?? '',
  address: customer.address ?? '',
})

export function ChangeCustomerDialog({ customer, onClose }: CustomerDialogProps) {
  const [before] = useState(() => valuesOf(customer))
  const { version, hasChanged, onError } = useSeenVersion(customer.version)
  const { form, submit, error, isPending } = useActionForm({
    schema,
    defaultValues: before,
    action: useChangeCustomer(customer.id),
    input: (values) => ({ expected_version: version, ...changes(before, values) }),
    onError,
    onDone: (result) => {
      tellSaved(result, 'It was saved.')
      onClose()
    },
  })
  return (
    <FormDialog
      title={`Change ${before.name}`}
      submitLabel="Save"
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      {hasChanged && <Latest values={changedSince(before, valuesOf(customer), LABELS)} />}
      <CustomerFields form={form} />
    </FormDialog>
  )
}

export function SwitchCustomerDialog({ customer, onClose }: CustomerDialogProps) {
  // After it was saved, the latest state says the opposite.
  const [{ name, status }] = useState(customer)
  const isOff = status === 'inactive'
  return (
    <TextDialog
      words={{
        title: isOff ? `Switch ${name} on again?` : `Switch off ${name}?`,
        description: isOff
          ? 'Their contact people can report problems again.'
          : 'Nobody can report a new problem for this customer. Open complaints go on.',
        label: 'Why?',
        hint: 'Saved in the audit log. The customer does not see it.',
        submitLabel: isOff ? 'Switch on' : 'Switch off',
        destructive: !isOff,
      }}
      max={MAX_REASON}
      allowed
      action={useChangeCustomer(customer.id)}
      input={(reason) => ({
        expected_version: customer.version,
        status: isOff ? ('active' as const) : ('inactive' as const),
        reason: reason || null,
      })}
      onDone={(result) => tellSaved(result, `${name} is switched ${isOff ? 'on' : 'off'}.`)}
      onClose={onClose}
    />
  )
}

const contactSchema = z.object({
  name: requiredText(MAX_NAME, 'Write a name.'),
  email: requiredText(MAX_EMAIL, 'Write an email address.'),
  phone: optionalText(MAX_PHONE),
})

export function AddContactDialog({ customer, onClose }: CustomerDialogProps) {
  const { form, submit, error, isPending } = useActionForm({
    schema: contactSchema,
    defaultValues: { name: '', email: '', phone: '' },
    action: useAddContact(customer.id),
    input: (values) => filled(values) as Schemas['ContactCreate'],
    onDone: (result) => {
      tellSaved(result, 'The contact person was added.')
      onClose()
    },
  })
  const { errors } = form.formState
  return (
    <FormDialog
      title={`Add a contact person for ${customer.name}`}
      description="This person can report problems for this customer after they were invited. No email is sent now."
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
    </FormDialog>
  )
}

interface SwitchContactDialogProps extends CustomerDialogProps {
  contact: Contact
}

export function SwitchContactDialog({ customer, contact, onClose }: SwitchContactDialogProps) {
  const [{ name, status }] = useState(contact)
  const isOff = status === 'inactive'
  return (
    <TextDialog
      words={{
        title: isOff ? `Switch ${name} on again?` : `Switch off ${name}?`,
        description: isOff
          ? `${name} sees the complaints of ${customer.name} again.`
          : `${name} no longer sees anything of ${customer.name}. Other customers are not affected.`,
        label: 'Why?',
        hint: 'Saved in the audit log. The person does not see it.',
        missing: 'Say why.',
        submitLabel: isOff ? 'Switch on' : 'Switch off',
        destructive: !isOff,
      }}
      max={MAX_REASON}
      allowed={contact.can_change_status}
      action={useChangeContact(customer.id, contact.user_id)}
      input={(reason) => ({
        expected_version: contact.version,
        status: isOff ? ('active' as const) : ('inactive' as const),
        reason,
      })}
      onDone={(result) => tellSaved(result, `${name} is switched ${isOff ? 'on' : 'off'}.`)}
      onClose={onClose}
    />
  )
}
