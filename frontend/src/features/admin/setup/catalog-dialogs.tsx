import { useState } from 'react'
import { z } from 'zod'
import { ConfirmDialog } from '@/components/forms/confirm-dialog'
import { Field } from '@/components/forms/field'
import { FormDialog } from '@/components/forms/form-dialog'
import { Latest } from '@/components/forms/latest'
import { optionalText, requiredText, useActionForm } from '@/components/forms/use-action-form'
import { useSeenVersion } from '@/components/forms/use-seen-version'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { changedSince, changes, filled } from '@/lib/changes'
import { CATALOGS } from './catalog-words'
import { MAX_CODE, MAX_DESCRIPTION, MAX_NAME } from './limits'
import {
  useAddEntry,
  useChangeEntry,
  useLatestEntry,
  type CatalogEntry,
  type CatalogKind,
  type NewEntry,
} from './queries'
import { tellSaved } from './saved'

const name = requiredText(MAX_NAME, 'Write a name.')
const description = optionalText(MAX_DESCRIPTION)
const newSchema = z.object({
  code: requiredText(MAX_CODE, 'Write a code.'),
  name,
  description,
})
const changeSchema = z.object({ name, description })

interface DialogProps {
  kind: CatalogKind
  onClose: () => void
}

export function AddEntryDialog({ kind, onClose }: DialogProps) {
  const { one, codeHint } = CATALOGS[kind]
  const { form, submit, error, isPending } = useActionForm({
    schema: newSchema,
    defaultValues: { code: '', name: '', description: '' },
    action: useAddEntry(kind),
    input: (values) => filled(values) as NewEntry,
    onDone: (result) => {
      tellSaved(result, 'It was added.')
      onClose()
    },
  })
  const { errors } = form.formState
  return (
    <FormDialog
      title={`Add ${one === 'equipment type' ? 'an' : 'a'} ${one}`}
      submitLabel="Add"
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      <Field label="Name" error={errors.name?.message}>
        {(control) => <Input autoComplete="off" {...control} {...form.register('name')} />}
      </Field>
      <Field label="Code" hint={codeHint} error={errors.code?.message}>
        {(control) => (
          <Input
            autoComplete="off"
            autoCapitalize="characters"
            spellCheck={false}
            {...control}
            {...form.register('code')}
          />
        )}
      </Field>
      {kind === 'skills' && (
        <Field label="Description" optional error={errors.description?.message}>
          {(control) => <Textarea {...control} {...form.register('description')} />}
        </Field>
      )}
    </FormDialog>
  )
}

interface EntryDialogProps extends DialogProps {
  /** As it was when the dialog was opened. */
  entry: CatalogEntry
}

const valuesOf = (entry: CatalogEntry) => ({
  name: entry.name,
  description: entry.description ?? '',
})

export function ChangeEntryDialog({ kind, entry, onClose }: EntryDialogProps) {
  const [before] = useState(() => valuesOf(entry))
  const { version, hasChanged, onError } = useSeenVersion(entry.version)
  const latest = useLatestEntry(kind, entry, hasChanged)
  const { form, submit, error, isPending } = useActionForm({
    schema: changeSchema,
    defaultValues: before,
    action: useChangeEntry(kind, entry.id),
    input: (values) => ({ expected_version: version, ...changes(before, values) }),
    onError,
    onDone: (result) => {
      tellSaved(result, 'It was saved.')
      onClose()
    },
  })
  const { errors } = form.formState
  return (
    <FormDialog
      title={`Change ${entry.name}`}
      description={`Code: ${entry.code}`}
      submitLabel="Save"
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      <Latest
        values={
          latest &&
          changedSince(before, valuesOf(latest), { name: 'Name', description: 'Description' })
        }
      />
      <Field label="Name" error={errors.name?.message}>
        {(control) => <Input autoComplete="off" {...control} {...form.register('name')} />}
      </Field>
      {kind === 'skills' && (
        <Field label="Description" optional error={errors.description?.message}>
          {(control) => <Textarea {...control} {...form.register('description')} />}
        </Field>
      )}
    </FormDialog>
  )
}

export function SwitchEntryDialog({ kind, entry, onClose }: EntryDialogProps) {
  const { version, onError } = useSeenVersion(entry.version)
  const { active, name } = entry
  return (
    <ConfirmDialog
      title={active ? `Switch off ${name}?` : `Switch ${name} on again?`}
      description={active ? CATALOGS[kind].off : 'It can be chosen again.'}
      submitLabel={active ? 'Switch off' : 'Switch on'}
      destructive={active}
      action={useChangeEntry(kind, entry.id)}
      input={() => ({ expected_version: version, active: !active })}
      onError={onError}
      onDone={(result) => tellSaved(result, `${name} is switched ${active ? 'off' : 'on'}.`)}
      onClose={onClose}
    />
  )
}
