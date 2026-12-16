import { useState } from 'react'
import { toast } from 'sonner'
import { z } from 'zod'
import { Field } from '@/components/forms/field'
import { FormDialog } from '@/components/forms/form-dialog'
import { Latest } from '@/components/forms/latest'
import { optionalText, useActionForm } from '@/components/forms/use-action-form'
import { useSeenVersion } from '@/components/forms/use-seen-version'
import { Input } from '@/components/ui/input'
import { changedSince } from '@/lib/changes'
import { useRename, type Conversation } from './queries'

/** As the API allows it. */
const MAX_TITLE = 100
const schema = z.object({ title: optionalText(MAX_TITLE) })

interface RenameDialogProps {
  conversation: Conversation
  onClose: () => void
}

export function RenameDialog({ conversation, onClose }: RenameDialogProps) {
  const [before] = useState(() => ({ title: conversation.title }))
  const { version, hasChanged, onError } = useSeenVersion(conversation.version)
  const { form, submit, error, isPending } = useActionForm({
    schema,
    defaultValues: before,
    action: useRename(conversation.conversation_id),
    input: ({ title }) => ({ title: title.trim() || null, expected_version: version }),
    onError,
    onDone: ({ title }) => {
      toast.success(`The name is now “${title}”.`)
      onClose()
    },
  })
  const latest = hasChanged
    ? changedSince(before, { title: conversation.title }, { title: 'Name' })
    : undefined
  return (
    <FormDialog
      title="Rename this chat"
      submitLabel="Save"
      allowed={conversation.allowed_actions.includes('rename')}
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      <Latest values={latest} />
      <Field
        label="Name"
        hint="Only you see it. Leave it empty to get the automatic name back."
        error={form.formState.errors.title?.message}
      >
        {(control) => <Input autoComplete="off" {...control} {...form.register('title')} />}
      </Field>
    </FormDialog>
  )
}
