import type { ReactNode } from 'react'
import type { UseMutationResult } from '@tanstack/react-query'
import { z } from 'zod'
import type { ApiError } from '@/lib/api/errors'
import { FormDialog } from './form-dialog'
import { useActionForm } from './use-action-form'

interface ConfirmDialogProps<Input, Result> {
  title: string
  description: ReactNode
  submitLabel: string
  destructive?: boolean
  allowed?: boolean
  action: UseMutationResult<Result, ApiError, Input>
  /** Called when the person confirms, so a version is the latest one. */
  input: () => Input
  onDone: (result: Result) => void
  /** True: the screen shows this error itself. */
  onError?: (error: ApiError) => boolean
  onClose: () => void
}

const schema = z.object({})

/** A change that only needs a yes. */
export function ConfirmDialog<Input, Result>({
  action,
  input,
  onDone,
  onError,
  onClose,
  ...words
}: ConfirmDialogProps<Input, Result>) {
  const { submit, error, isPending } = useActionForm({
    schema,
    defaultValues: {},
    action,
    input,
    onError,
    onDone: (result) => {
      onClose()
      onDone(result)
    },
  })
  return (
    <FormDialog
      {...words}
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    />
  )
}
