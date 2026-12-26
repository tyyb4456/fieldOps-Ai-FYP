import { useRef } from 'react'
import { Field } from '@/components/forms/field'
import { useActionForm } from '@/components/forms/use-action-form'
import { Input } from '@/components/ui/input'
import { detailsOf, detailsSchema, valuesOf } from './details'
import { DetailsFields } from './details-fields'
import { useAddDocument } from './queries'
import { FileField, Send } from './upload-parts'
import { useChosenFile } from './use-chosen-file'

export function DocumentForm({ onDone }: { onDone: (documentId: string) => void }) {
  const action = useAddDocument()
  const chosen = useChosenFile()
  const input = useRef<HTMLInputElement>(null)
  const { form, submit, error, isPending } = useActionForm({
    schema: detailsSchema,
    defaultValues: valuesOf(),
    action,
    input: (values) => ({
      details: { ...detailsOf(values), revision: values.revision.trim() || null },
      // Checked before the form is sent.
      file: chosen.file!,
      onProgress: chosen.setProgress,
    }),
    onDone: ({ document_id }) => onDone(document_id),
  })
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
      <DetailsFields form={form}>
        <Field
          label="Revision"
          optional
          hint="As it stands on the document, such as Rev. C."
          error={errors.revision?.message}
        >
          {(control) => <Input {...control} {...form.register('revision')} />}
        </Field>
      </DetailsFields>
      <Send
        failure={action.error}
        message={error}
        isPending={isPending}
        progress={chosen.progress}
      />
    </form>
  )
}
