import { useState } from 'react'
import { zodResolver } from '@hookform/resolvers/zod'
import type { UseMutationResult } from '@tanstack/react-query'
import {
  useForm,
  type DefaultValues,
  type FieldValues,
  type Path,
  type UseFormReturn,
} from 'react-hook-form'
import { z } from 'zod'
import { ApiError, messageOf } from '@/lib/api/errors'

interface ActionFormOptions<Values extends FieldValues, Input, Result> {
  /** Only for quick help while typing. The backend decides. */
  schema: z.ZodType<Values, Values>
  defaultValues: DefaultValues<Values>
  /** From `useAction`. */
  action: UseMutationResult<Result, ApiError, Input>
  /** What is sent. Called when the person sends it, so a version is the latest one. */
  input: (values: Values) => Input
  onDone: (result: Result) => void
  /** For names that differ between the API and the form. */
  fieldNames?: Record<string, Path<Values>>
  /** True: the screen shows this error itself. */
  onError?: (error: ApiError) => boolean
}

/** A form that makes one change. What the person typed stays until the change is made. */
export function useActionForm<Values extends FieldValues, Input, Result>({
  schema,
  defaultValues,
  action,
  input,
  onDone,
  fieldNames,
  onError,
}: ActionFormOptions<Values, Input, Result>) {
  const form = useForm<Values>({ resolver: zodResolver(schema), defaultValues })
  const [error, setError] = useState<string | null>(null)

  const submit = form.handleSubmit(async (values) => {
    setError(null)
    let result: Result
    try {
      result = await action.mutateAsync(input(values))
    } catch (failure) {
      if (!(failure instanceof ApiError)) throw failure
      if (!onError?.(failure)) setError(showErrors(form, failure, fieldNames))
      return
    }
    onDone(result)
  })
  return { form, submit, error, isPending: action.isPending }
}

/** Puts each problem beside its field, and returns what belongs to none of them. */
function showErrors<Values extends FieldValues>(
  form: UseFormReturn<Values>,
  error: ApiError,
  fieldNames: Record<string, Path<Values>> = {},
): string | null {
  const values = form.getValues()
  let placed = 0
  const others: string[] = []
  for (const { field, problem } of error.details.fields ?? []) {
    // "answers.details.str" also belongs to "answers.details".
    const name = Object.keys(fieldNames).find((key) => field === key || field.startsWith(`${key}.`))
    const target = name ? fieldNames[name] : field in values ? (field as Path<Values>) : undefined
    if (target) form.setError(target, { message: problem }, { shouldFocus: placed++ === 0 })
    else others.push(problem)
  }
  if (placed > 0 && others.length === 0) return null
  return [messageOf(error), ...others.filter((text) => text !== error.message)].join(' ')
}

/** Up to the longest length that the API takes. */
export const optionalText = (max: number) =>
  z
    .string()
    .refine((text) => text.trim().length <= max, `This is too long. Use at most ${max} characters.`)

export const requiredText = (max: number, missing: string) =>
  optionalText(max).refine((text) => text.trim().length > 0, missing)
