/** What a customer does with a complaint that is there already (Doc 10 §6.5). */

import type { UseMutationResult } from '@tanstack/react-query'
import { toast } from 'sonner'
import { z } from 'zod'
import { Field } from '@/components/forms/field'
import { FormDialog } from '@/components/forms/form-dialog'
import { requiredText, useActionForm } from '@/components/forms/use-action-form'
import { Textarea } from '@/components/ui/textarea'
import type { Complaint } from '@/features/complaints/queries'
import { FilePicker } from '@/features/files/file-picker'
import { useUploads, waitFor } from '@/features/files/use-uploads'
import { useAnswer, type Question } from '@/features/questions/use-answer'
import type { ApiError } from '@/lib/api/errors'
import { useAddNote, useCancelComplaint, useReopen, useResolve } from './queries'

const MAX_NOTE = 4000
const MAX_REASON = 2000

interface DialogProps {
  /** The latest state, also after a conflict: its version is sent. */
  complaint: Complaint
  /** Text that the person has typed somewhere else already. */
  startWith?: string
  onClose: () => void
  onDone?: () => void
}

interface NoteDialogProps extends Omit<DialogProps, 'complaint'> {
  complaint: Pick<Complaint, 'complaint_id' | 'display_reference' | 'allowed_actions'>
}

const noteSchema = z.object({ body: requiredText(MAX_NOTE, 'Write something first.') })

export function NoteDialog({ complaint, startWith = '', onClose, onDone }: NoteDialogProps) {
  const uploads = useOwnDrafts(complaint.complaint_id)
  const { form, submit, error, isPending } = useActionForm({
    schema: noteSchema,
    defaultValues: { body: startWith },
    action: useAddNote(),
    input: ({ body }) => ({
      complaintId: complaint.complaint_id,
      body: { body, evidence_ids: uploads.ids },
    }),
    onDone: () => {
      toast.success(`Your details were added to ${complaint.display_reference}.`)
      onClose()
      onDone?.()
    },
  })
  return (
    <FormDialog
      title={`Add details to ${complaint.display_reference}`}
      description="Our team and the technician can read this. It cannot be changed later."
      submitLabel="Add details"
      allowed={complaint.allowed_actions.includes('add_note')}
      error={error}
      wait={waitFor(uploads)}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      <Field label="What else should we know?" error={form.formState.errors.body?.message}>
        {(control) => <Textarea {...control} {...form.register('body')} />}
      </Field>
      <FilePicker uploads={uploads} />
    </FormDialog>
  )
}

const notFixedSchema = z.object({
  comment: requiredText(MAX_REASON, 'Tell us what is still wrong.'),
})

export function NotFixedDialog({ complaint, onClose }: DialogProps) {
  return (
    <StillAProblem
      complaintId={complaint.complaint_id}
      allowed={complaint.allowed_actions.includes('confirm_resolution')}
      action={useResolve()}
      input={(comment, evidence_ids) => ({
        complaintId: complaint.complaint_id,
        body: {
          outcome: 'not_fixed' as const,
          comment,
          expected_version: complaint.version,
          evidence_ids,
        },
      })}
      onClose={onClose}
    />
  )
}

interface NotFixedAnswerProps {
  question: Question
  allowed: boolean
  onClose: () => void
}

/** The same in a chat, where only the question is known. */
export function NotFixedAnswerDialog({ question, allowed, onClose }: NotFixedAnswerProps) {
  return (
    <StillAProblem
      complaintId={question.complaint_id}
      allowed={allowed}
      action={useAnswer()}
      input={(comment, evidence_ids) => ({
        questionId: question.id,
        answers: { outcome: 'not_fixed', comment },
        evidence_ids,
      })}
      onClose={onClose}
    />
  )
}

interface StillAProblemProps<Input, Result> {
  complaintId: string
  allowed: boolean
  action: UseMutationResult<Result, ApiError, Input>
  input: (comment: string, evidenceIds: string[]) => Input
  onClose: () => void
}

function StillAProblem<Input, Result>({
  complaintId,
  allowed,
  action,
  input,
  onClose,
}: StillAProblemProps<Input, Result>) {
  const uploads = useOwnDrafts(complaintId)
  const { form, submit, error, isPending } = useActionForm({
    schema: notFixedSchema,
    defaultValues: { comment: '' },
    action,
    input: ({ comment }) => input(comment, uploads.ids),
    fieldNames: { comment: 'comment', 'answers.comment': 'comment' },
    onDone: () => {
      toast.success('Thank you. Our team looks at it again.')
      onClose()
    },
  })
  return (
    <FormDialog
      title="It is still a problem"
      description="Our team reads this and decides what to do next."
      submitLabel="Send"
      allowed={allowed}
      error={error}
      wait={waitFor(uploads)}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      <Field label="What is still wrong?" error={form.formState.errors.comment?.message}>
        {(control) => <Textarea {...control} {...form.register('comment')} />}
      </Field>
      <FilePicker uploads={uploads} label="Photos and files of what is wrong" />
    </FormDialog>
  )
}

const reopenSchema = z.object({
  reason: requiredText(MAX_REASON, 'Tell us why you open it again.'),
})

export function ReopenDialog({ complaint, startWith = '', onClose, onDone }: DialogProps) {
  const uploads = useOwnDrafts(complaint.complaint_id)
  const { form, submit, error, isPending } = useActionForm({
    schema: reopenSchema,
    defaultValues: { reason: startWith },
    action: useReopen(),
    input: ({ reason }) => ({
      complaintId: complaint.complaint_id,
      body: { reason, expected_version: complaint.version, evidence_ids: uploads.ids },
    }),
    onDone: () => {
      toast.success(`${complaint.display_reference} is open again. Our team looks at it.`)
      onClose()
      onDone?.()
    },
  })
  return (
    <FormDialog
      title={`Reopen ${complaint.display_reference}`}
      description="Use this when the same problem is back."
      submitLabel="Reopen"
      allowed={complaint.allowed_actions.includes('reopen')}
      error={error}
      wait={waitFor(uploads)}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      <Field label="What is wrong now?" error={form.formState.errors.reason?.message}>
        {(control) => <Textarea {...control} {...form.register('reason')} />}
      </Field>
      <FilePicker uploads={uploads} />
    </FormDialog>
  )
}

/** Saved for this form only. They are part of the complaint once the form is sent. */
const useOwnDrafts = (complaintId: string) => useUploads({ target: { complaintId }, draft: true })

const cancelSchema = z.object({
  reason_text: requiredText(MAX_REASON, 'Tell us why you want to cancel.'),
})

/** The backend decides what happens, and its answer decides what the person reads. */
export function CancelDialog({ complaint, onClose }: DialogProps) {
  const asks = complaint.allowed_actions.includes('ask_to_cancel')
  const { form, submit, error, isPending } = useActionForm({
    schema: cancelSchema,
    defaultValues: { reason_text: '' },
    action: useCancelComplaint(),
    input: ({ reason_text }) => ({
      complaintId: complaint.complaint_id,
      body: { reason_text, expected_version: complaint.version },
    }),
    onDone: ({ result }) => {
      if (result === 'cancelled') {
        toast.success(`${complaint.display_reference} is cancelled.`)
      } else {
        toast('We have asked our team to cancel it.', {
          description: 'Work has started already, so they decide. It is not cancelled yet.',
        })
      }
      onClose()
    },
  })
  return (
    <FormDialog
      title={asks ? 'Ask to cancel?' : 'Cancel this complaint?'}
      description={
        asks
          ? 'Work has started already, so our team decides. The work goes on until then.'
          : 'We stop, and tell everyone who is involved.'
      }
      submitLabel={asks ? 'Ask to cancel' : 'Cancel complaint'}
      destructive
      allowed={asks || complaint.allowed_actions.includes('cancel')}
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      <Field label="Why?" error={form.formState.errors.reason_text?.message}>
        {(control) => <Textarea {...control} {...form.register('reason_text')} />}
      </Field>
    </FormDialog>
  )
}
