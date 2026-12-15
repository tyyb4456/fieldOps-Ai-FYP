import { useState } from 'react'
import { Choice, ChoiceField, Field } from '@/components/forms/field'
import { FormDialog } from '@/components/forms/form-dialog'
import { useActionForm } from '@/components/forms/use-action-form'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { symptomName } from '@/features/complaints/words'
import { FilePicker } from '@/features/files/file-picker'
import type { Target } from '@/features/files/queries'
import { useUploads, waitFor } from '@/features/files/use-uploads'
import { answerSchema, toAnswers, type Typed } from './answers'
import { answerTarget, useAnswer, type Question } from './use-answer'

interface AnswerDialogProps {
  /** As it was when the person opened it, so it stays readable after somebody else answered. */
  question: Question
  allowed: boolean
  onClose: () => void
  onDone: () => void
}

/** The question says which fields there are. */
export function AnswerDialog({ question, allowed, onClose, onDone }: AnswerDialogProps) {
  const { fields } = question
  const [target] = useState<Target | null>(() => answerTarget(question))
  const uploads = useUploads({ target, draft: true })
  const { form, submit, error, isPending } = useActionForm({
    schema: answerSchema(fields),
    defaultValues: Object.fromEntries(fields.map(({ key }) => [key, ''])) as Typed,
    action: useAnswer(),
    input: (typed) => ({
      questionId: question.id,
      answers: toAnswers(fields, typed),
      evidence_ids: uploads.ids,
    }),
    fieldNames: Object.fromEntries(
      fields.flatMap(({ key }) => [
        [key, key],
        [`answers.${key}`, key],
      ]),
    ),
    onDone,
  })
  return (
    <FormDialog
      title={`Question about ${question.complaint_reference}`}
      description={<span className="whitespace-pre-wrap">{question.prompt}</span>}
      submitLabel="Send answer"
      allowed={allowed}
      error={error}
      wait={waitFor(uploads)}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      {fields.map((field) => {
        const shared = {
          label: field.label,
          hint: field.hint ?? undefined,
          optional: !field.required,
          error: form.formState.errors[field.key]?.message,
        }
        if (field.type === 'boolean' || field.type === 'choice') {
          const options =
            field.type === 'choice'
              ? field.options.map((option) => [option, symptomName(option)] as const)
              : ([
                  ['true', 'Yes'],
                  ['false', 'No'],
                ] as const)
          return (
            <ChoiceField key={field.key} {...shared}>
              {options.map(([value, title]) => (
                <Choice key={value} value={value} title={title} {...form.register(field.key)} />
              ))}
            </ChoiceField>
          )
        }
        return (
          <Field key={field.key} {...shared}>
            {(control) =>
              field.type === 'number' ? (
                <Input inputMode="decimal" {...control} {...form.register(field.key)} />
              ) : (
                <Textarea {...control} {...form.register(field.key)} />
              )
            }
          </Field>
        )
      })}
      {target && <FilePicker uploads={uploads} />}
    </FormDialog>
  )
}
