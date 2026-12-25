import { useRef } from 'react'
import { useFieldArray } from 'react-hook-form'
import { z } from 'zod'
import { Choice, ChoiceField, Field } from '@/components/forms/field'
import { optionalText, requiredText, useActionForm } from '@/components/forms/use-action-form'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { NativeSelect } from '@/components/ui/native-select'
import { useAddDocument, type NewDocument } from './queries'
import { FileField, Send } from './upload-parts'
import { useChosenFile } from './use-chosen-file'
import { DOC_TYPES, LANGUAGES } from './words'

const MAX_EQUIPMENT = 50

const schema = z.object({
  title: requiredText(200, 'Give the document a title.'),
  doc_type: z.enum(['manual', 'parts']),
  publisher: optionalText(200),
  revision: optionalText(50),
  language: z.string(),
  audience: z.enum(['technical', 'customer']),
  equipment: z.array(
    z.object({
      manufacturer: requiredText(120, 'Name the manufacturer.'),
      model: requiredText(120, 'Name the model.'),
    }),
  ),
})
type Values = z.infer<typeof schema>

const text = (value: string) => value.trim() || null

const detailsOf = (values: Values): NewDocument => ({
  title: values.title.trim(),
  doc_type: values.doc_type,
  publisher: text(values.publisher),
  revision: text(values.revision),
  language: values.language,
  audience: values.audience,
  equipment: values.equipment.map(({ manufacturer, model }) => ({
    manufacturer: manufacturer.trim(),
    model: model.trim(),
  })),
})

export function DocumentForm({ onDone }: { onDone: (documentId: string) => void }) {
  const action = useAddDocument()
  const chosen = useChosenFile()
  const input = useRef<HTMLInputElement>(null)
  const { form, submit, error, isPending } = useActionForm({
    schema,
    defaultValues: {
      title: '',
      doc_type: 'manual',
      publisher: '',
      revision: '',
      language: 'en',
      audience: 'technical',
      equipment: [],
    } satisfies Values,
    action,
    input: (values) => ({
      details: detailsOf(values),
      // Checked before the form is sent.
      file: chosen.file!,
      onProgress: chosen.setProgress,
    }),
    onDone: ({ document_id }) => onDone(document_id),
  })
  const equipment = useFieldArray({ control: form.control, name: 'equipment' })
  const { errors } = form.formState

  return (
    <form
      noValidate
      onSubmit={(event) => {
        event.preventDefault()
        if (chosen.check()) return void submit(event)
        input.current?.focus()
        // The other problems should show at the same time.
        return void form.trigger()
      }}
      className="flex max-w-2xl flex-col items-start gap-6 *:w-full"
    >
      <FileField chosen={chosen} inputRef={input} onChange={() => action.reset()} />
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
              {LANGUAGES.map(([code, name]) => (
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
        <Field
          label="Revision"
          optional
          hint="As it stands on the document, such as Rev. C."
          error={errors.revision?.message}
        >
          {(control) => <Input {...control} {...form.register('revision')} />}
        </Field>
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
              className="grid w-full items-start gap-4 rounded-lg border p-4 sm:grid-cols-2"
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
      <Send
        failure={action.error}
        message={error}
        isPending={isPending}
        progress={chosen.progress}
      />
    </form>
  )
}
