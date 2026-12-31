import type { ReactNode } from 'react'
import { useFieldArray, type UseFormReturn } from 'react-hook-form'
import { Choice, ChoiceField, Field } from '@/components/forms/field'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { NativeSelect } from '@/components/ui/native-select'
import type { DetailsValues } from './details'
import { DOC_TYPES, LANGUAGES } from './words'

const MAX_EQUIPMENT = 50

interface DetailsFieldsProps {
  form: UseFormReturn<DetailsValues>
  /** Beside the publisher. */
  children?: ReactNode
}

export function DetailsFields({ form, children }: DetailsFieldsProps) {
  const equipment = useFieldArray({ control: form.control, name: 'equipment' })
  const { errors } = form.formState
  const language = form.getValues('language')
  // One that the list does not know, for example from the API, must not get lost.
  const languages = LANGUAGES.some(([code]) => code === language)
    ? LANGUAGES
    : [...LANGUAGES, [language, language] as const]
  return (
    <>
      <Field label="Title" error={errors.title?.message}>
        {(control) => <Input {...control} {...form.register('title')} />}
      </Field>
      <div className="grid gap-6 sm:grid-cols-2">
        <Field label="Kind">
          {(control) => (
            <NativeSelect {...control} {...form.register('doc_type')}>
              {Object.entries(DOC_TYPES).map(([kind, name]) => (
                <option key={kind} value={kind}>
                  {name}
                </option>
              ))}
            </NativeSelect>
          )}
        </Field>
        <Field label="Language">
          {(control) => (
            <NativeSelect {...control} {...form.register('language')}>
              {languages.map(([code, name]) => (
                <option key={code} value={code}>
                  {name}
                </option>
              ))}
            </NativeSelect>
          )}
        </Field>
        <Field label="Publisher" optional error={errors.publisher?.message}>
          {(control) => <Input {...control} {...form.register('publisher')} />}
        </Field>
        {children}
      </div>
      <ChoiceField label="Who may get answers from it?">
        <Choice
          title="Technicians and admins"
          detail="For service manuals and everything that needs training."
          value="technical"
          {...form.register('audience')}
        />
        <Choice
          title="Customers too"
          detail="Only for what every customer may read, such as an operating manual."
          value="customer"
          {...form.register('audience')}
        />
      </ChoiceField>
      <fieldset className="flex min-w-0 flex-col items-start gap-4">
        <legend className="mb-2 text-sm font-medium">
          Equipment <span className="font-normal text-muted-foreground">(optional)</span>
        </legend>
        <p className="text-sm text-muted-foreground">
          The models that it is about. Without any, it counts for all equipment.
        </p>
        {equipment.fields.map((field, at) => {
          const wrong = errors.equipment?.[at]
          return (
            <div
              key={field.id}
              role="group"
              aria-label={`Model ${at + 1}`}
              className="grid w-full items-start gap-4 rounded-2xl border bg-card p-4 sm:grid-cols-2"
            >
              <Field label="Manufacturer" error={wrong?.manufacturer?.message}>
                {(control) => (
                  <Input {...control} {...form.register(`equipment.${at}.manufacturer`)} />
                )}
              </Field>
              <Field label="Model" error={wrong?.model?.message}>
                {(control) => <Input {...control} {...form.register(`equipment.${at}.model`)} />}
              </Field>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="justify-self-start"
                aria-label={`Remove model ${at + 1}`}
                onClick={() => equipment.remove(at)}
              >
                Remove
              </Button>
            </div>
          )
        })}
        {equipment.fields.length < MAX_EQUIPMENT && (
          <Button
            type="button"
            variant="outline"
            onClick={() => equipment.append({ manufacturer: '', model: '' })}
          >
            Add a model
          </Button>
        )}
      </fieldset>
    </>
  )
}
