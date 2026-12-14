import { useState } from 'react'
import type { UseFormReturn } from 'react-hook-form'
import { useNavigate } from 'react-router'
import { z } from 'zod'
import { Field } from '@/components/forms/field'
import { FormDialog } from '@/components/forms/form-dialog'
import { Latest } from '@/components/forms/latest'
import { TextDialog } from '@/components/forms/text-dialog'
import { optionalText, useActionForm } from '@/components/forms/use-action-form'
import { useSeenVersion } from '@/components/forms/use-seen-version'
import { LoadingState, QueryState } from '@/components/states'
import { Input } from '@/components/ui/input'
import { NativeSelect } from '@/components/ui/native-select'
import { Textarea } from '@/components/ui/textarea'
import type { Schemas } from '@/lib/api/client'
import { changedSince, changes, filled } from '@/lib/changes'
import { CustomerChoices } from './customer-choices'
import { MAX_ADDRESS, MAX_NAME, MAX_NOTE, MAX_REASON, MAX_REFERENCE } from './limits'
import { setupPath } from './paths'
import {
  useAddAsset,
  useChangeAsset,
  useWholeCatalog,
  type Asset,
  type CatalogKind,
  type Customer,
} from './queries'
import { tellSaved } from './saved'
import { assetName } from './words'

const schema = z.object({
  asset_type_id: z.string().min(1, 'Choose a type.'),
  service_region_id: z.string(),
  external_ref: optionalText(MAX_REFERENCE),
  manufacturer: optionalText(MAX_NAME),
  model: optionalText(MAX_NAME),
  serial_number: optionalText(MAX_REFERENCE),
  site_address: optionalText(MAX_ADDRESS),
  location: optionalText(MAX_ADDRESS),
  install_date: z.string(),
  notes: optionalText(MAX_NOTE),
})
const newSchema = schema.extend({
  customer_account_id: z.string().min(1, 'Choose a customer.'),
})
type Values = z.infer<typeof schema>

const LABELS: Record<keyof Values, string> = {
  asset_type_id: 'Type',
  service_region_id: 'Region',
  external_ref: 'Reference',
  manufacturer: 'Manufacturer',
  model: 'Model',
  serial_number: 'Serial number',
  site_address: 'Address',
  location: 'Where is it exactly?',
  install_date: 'Installed on',
  notes: 'Notes',
}

const EMPTY: Values = {
  asset_type_id: '',
  service_region_id: '',
  external_ref: '',
  manufacturer: '',
  model: '',
  serial_number: '',
  site_address: '',
  location: '',
  install_date: '',
  notes: '',
}

interface AssetFieldsProps {
  form: UseFormReturn<Values>
  /** What it had when the form was opened. It can stay, also when it was switched off since. */
  before: Values
}

function AssetFields({ form, before }: AssetFieldsProps) {
  const { errors } = form.formState
  const text = (name: keyof Values, hint?: string) => (
    <Field label={LABELS[name]} hint={hint} optional error={errors[name]?.message}>
      {(control) => <Input autoComplete="off" {...control} {...form.register(name)} />}
    </Field>
  )
  return (
    <>
      <EntrySelect
        kind="asset-types"
        name="asset_type_id"
        none="Choose…"
        form={form}
        before={before}
      />
      <EntrySelect
        kind="regions"
        name="service_region_id"
        none="No region"
        hint="Technicians who work there can get the job."
        form={form}
        before={before}
      />
      {text('external_ref', 'Your own number for it. Only one can have it.')}
      <div className="grid items-start gap-4 sm:grid-cols-2">
        {text('manufacturer')}
        {text('model')}
        {text('serial_number')}
        <Field label={LABELS.install_date} optional error={errors.install_date?.message}>
          {(control) => <Input type="date" {...control} {...form.register('install_date')} />}
        </Field>
      </div>
      {text('site_address')}
      {text('location', 'For example: cellar, second door on the left.')}
      <Field label={LABELS.notes} hint="Only for your team." optional error={errors.notes?.message}>
        {(control) => <Textarea {...control} {...form.register('notes')} />}
      </Field>
    </>
  )
}

interface EntrySelectProps extends AssetFieldsProps {
  kind: CatalogKind
  name: 'asset_type_id' | 'service_region_id'
  none: string
  hint?: string
}

function EntrySelect({ kind, name, none, hint, form, before }: EntrySelectProps) {
  const query = useWholeCatalog(kind)
  return (
    <QueryState query={query} loading={<LoadingState rows={1} />}>
      {(entries) => (
        <Field label={LABELS[name]} hint={hint} error={form.formState.errors[name]?.message}>
          {(control) => (
            <NativeSelect {...control} {...form.register(name)}>
              <option value="">{none}</option>
              {entries
                .filter(({ id, active }) => active || id === before[name])
                .map((entry) => (
                  <option key={entry.id} value={entry.id}>
                    {entry.name}
                  </option>
                ))}
            </NativeSelect>
          )}
        </Field>
      )}
    </QueryState>
  )
}

interface AddAssetDialogProps {
  /** From the page of a customer. Without it, the person chooses one. */
  customer?: Customer
  onClose: () => void
}

export function AddAssetDialog({ customer, onClose }: AddAssetDialogProps) {
  const navigate = useNavigate()
  const [chosen, setChosen] = useState<Pick<Customer, 'id' | 'name' | 'account_ref'> | null>(
    customer ?? null,
  )
  const { form, submit, error, isPending } = useActionForm({
    schema: newSchema,
    defaultValues: { ...EMPTY, customer_account_id: customer?.id ?? '' },
    action: useAddAsset(),
    input: (values) => filled(values) as Schemas['AssetCreate'],
    onDone: (result) => {
      tellSaved(result, 'The equipment was added.')
      onClose()
      // On the page of a customer, the next one can follow.
      if (!customer) void navigate(setupPath.asset(result.id))
    },
  })
  return (
    <FormDialog
      title={customer ? `Add equipment for ${customer.name}` : 'Add equipment'}
      description="The customer cannot be changed later."
      submitLabel="Add"
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      {!customer && (
        <CustomerChoices
          name="customer_account_id"
          chosen={chosen}
          error={form.formState.errors.customer_account_id?.message}
          onlyActive
          onChoose={(one) => {
            setChosen(one)
            form.setValue('customer_account_id', one.id, {
              shouldValidate: form.formState.isSubmitted,
            })
          }}
        />
      )}
      <AssetFields form={form as unknown as UseFormReturn<Values>} before={EMPTY} />
    </FormDialog>
  )
}

interface AssetDialogProps {
  /** The latest state. */
  asset: Asset
  onClose: () => void
}

const valuesOf = (asset: Asset): Values => ({
  asset_type_id: asset.asset_type_id,
  service_region_id: asset.service_region_id ?? '',
  external_ref: asset.external_ref ?? '',
  manufacturer: asset.manufacturer ?? '',
  model: asset.model ?? '',
  serial_number: asset.serial_number ?? '',
  site_address: asset.site_address ?? '',
  location: asset.location ?? '',
  install_date: asset.install_date ?? '',
  notes: asset.notes ?? '',
})

/** With names instead of IDs. */
const shownOf = (asset: Asset): Values => ({
  ...valuesOf(asset),
  asset_type_id: asset.asset_type_name,
  service_region_id: asset.service_region_name ?? '',
})

export function ChangeAssetDialog({ asset, onClose }: AssetDialogProps) {
  const [opened] = useState(asset)
  const [before] = useState(() => valuesOf(asset))
  const { version, hasChanged, onError } = useSeenVersion(asset.version)
  const { form, submit, error, isPending } = useActionForm({
    schema,
    defaultValues: before,
    action: useChangeAsset(asset.id),
    input: (values) =>
      ({
        expected_version: version,
        ...changes(before, values),
      }) as Schemas['AssetUpdate'],
    onError,
    onDone: (result) => {
      tellSaved(result, 'It was saved.')
      onClose()
    },
  })
  return (
    <FormDialog
      title={`Change ${assetName(opened)}`}
      description={`Belongs to ${asset.customer_name}. This cannot be changed.`}
      submitLabel="Save"
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      {hasChanged && <Latest values={changedSince(shownOf(opened), shownOf(asset), LABELS)} />}
      <AssetFields form={form} before={before} />
    </FormDialog>
  )
}

export function RetireAssetDialog({ asset, onClose }: AssetDialogProps) {
  // After it was saved, the latest state says the opposite.
  const [opened] = useState(asset)
  const name = assetName(opened)
  const isRetired = opened.status === 'retired'
  return (
    <TextDialog
      words={{
        title: isRetired ? `Bring ${name} back?` : `Retire ${name}?`,
        description: isRetired
          ? 'Customers can report problems with it again.'
          : 'Nobody can report a new problem with it. Its history stays, and you can bring it back.',
        label: 'Why?',
        hint: 'Saved in the audit log. The customer does not see it.',
        submitLabel: isRetired ? 'Bring back' : 'Retire',
        destructive: !isRetired,
      }}
      max={MAX_REASON}
      allowed
      action={useChangeAsset(asset.id)}
      input={(reason) => ({
        expected_version: asset.version,
        status: isRetired ? ('active' as const) : ('retired' as const),
        reason: reason || null,
      })}
      onDone={(result) =>
        tellSaved(result, isRetired ? `${name} is in use again.` : `${name} is retired.`)
      }
      onClose={onClose}
    />
  )
}
