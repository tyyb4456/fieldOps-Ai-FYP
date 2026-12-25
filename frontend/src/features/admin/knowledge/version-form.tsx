import { useRef } from 'react'
import { z } from 'zod'
import { Field } from '@/components/forms/field'
import { optionalText, useActionForm } from '@/components/forms/use-action-form'
import { Input } from '@/components/ui/input'
import { useAddVersion } from './queries'
import { FileField, Send } from './upload-parts'
import { useChosenFile } from './use-chosen-file'

const schema = z.object({ revision: optionalText(50) })

export function VersionForm({ documentId, onDone }: { documentId: string; onDone: () => void }) {
  const action = useAddVersion(documentId)
  const chosen = useChosenFile()
  const input = useRef<HTMLInputElement>(null)
  const { form, submit, error, isPending } = useActionForm({
    schema,
    defaultValues: { revision: '' },
    action,
    input: ({ revision }) => ({
      details: { revision: revision.trim() || null },
      // Checked before the form is sent.
      file: chosen.file!,
      onProgress: chosen.setProgress,
    }),
    onDone,
  })
  return (
    <form
      noValidate
      onSubmit={(event) => {
        event.preventDefault()
        if (chosen.check()) return void submit(event)
        return input.current?.focus()
      }}
      className="flex max-w-2xl flex-col items-start gap-6 *:w-full"
    >
      <FileField chosen={chosen} inputRef={input} onChange={() => action.reset()} />
      <Field
        label="Revision"
        optional
        hint="As it stands on the document, such as Rev. C."
        error={form.formState.errors.revision?.message}
      >
        {(control) => <Input {...control} {...form.register('revision')} />}
      </Field>
      <Send
        failure={action.error}
        message={error}
        isPending={isPending}
        progress={chosen.progress}
      />
    </form>
  )
}
