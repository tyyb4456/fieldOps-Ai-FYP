import type { ReactNode } from 'react'
import type { UseMutationResult } from '@tanstack/react-query'
import { z } from 'zod'
import { Textarea } from '@/components/ui/textarea'
import type { ApiError } from '@/lib/api/errors'
import { Field } from './field'
import { FormDialog } from './form-dialog'
import { optionalText, requiredText, useActionForm } from './use-action-form'

export interface TextDialogWords {
  title: string
  description?: ReactNode
  /** Of the text. */
  label: string
  /** Who reads it. */
  hint?: string
  /** What to say when the text is missing. Without it, the text is optional. */
  missing?: string
  submitLabel: string
  destructive?: boolean
}

interface TextDialogProps<Input, Result> {
  words: TextDialogWords
  max?: number
  allowed: boolean
  action: UseMutationResult<Result, ApiError, Input>
  /** Called when the person sends it, so a version is the latest one. */
  input: (text: string) => Input
  onDone: (result: Result) => void
  onClose: () => void
  children?: ReactNode
}

const MAX_COMMENT = 2000

/** A change with one text, such as a reason. */
export function TextDialog<Input, Result>({
  words,
  max = MAX_COMMENT,
  allowed,
  action,
  input,
  onDone,
  onClose,
  children,
}: TextDialogProps<Input, Result>) {
  const { form, submit, error, isPending } = useActionForm({
    schema: z.object({
      text: words.missing ? requiredText(max, words.missing) : optionalText(max),
    }),
    defaultValues: { text: '' },
    action,
    input: ({ text }) => input(text.trim()),
    onDone: (result) => {
      onClose()
      onDone(result)
    },
    // The same text has another name in each request.
    fieldNames: { comment: 'text', reason: 'text', reason_text: 'text', description: 'text' },
  })
  return (
    <FormDialog
      title={words.title}
      description={words.description}
      submitLabel={words.submitLabel}
      destructive={words.destructive}
      allowed={allowed}
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      {children}
      <Field
        label={words.label}
        hint={words.hint}
        optional={!words.missing}
        error={form.formState.errors.text?.message}
      >
        {(control) => <Textarea {...control} {...form.register('text')} />}
      </Field>
    </FormDialog>
  )
}
