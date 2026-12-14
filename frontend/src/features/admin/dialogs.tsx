/** What an admin does with a complaint outside of a review (Doc 10 §6.5). */

import { useState } from 'react'
import { useController } from 'react-hook-form'
import { toast } from 'sonner'
import { z } from 'zod'
import { Choice, ChoiceField, Field } from '@/components/forms/field'
import { FormDialog } from '@/components/forms/form-dialog'
import { TextDialog } from '@/components/forms/text-dialog'
import { optionalText, useActionForm } from '@/components/forms/use-action-form'
import { LoadMore } from '@/components/load-more'
import { SearchField } from '@/components/search-field'
import { LoadingState, QueryState } from '@/components/states'
import { NativeSelect } from '@/components/ui/native-select'
import { Textarea } from '@/components/ui/textarea'
import type { Complaint, ListedComplaint } from '@/features/complaints/queries'
import { PRIORITIES, SEVERITIES } from '@/features/complaints/words'
import type { Question } from '@/features/questions/use-answer'
import { formatDate } from '@/lib/format'
import {
  useCancelAsAdmin,
  usePossibleOriginals,
  useUpdateComplaint,
  useWithdrawQuestion,
} from './queries'
import { STATUS } from './words'

interface DialogProps {
  /** The latest state, also after a conflict: its version is sent. */
  complaint: Complaint
  onClose: () => void
}

const MAX_REASON = 2000
const MAX_AUDIT_REASON = 500

export function CancelDialog({ complaint, onClose }: DialogProps) {
  const reference = complaint.display_reference
  return (
    <TextDialog
      words={{
        title: `Cancel ${reference}?`,
        description: 'The work stops, and nobody can start it again.',
        label: 'Why?',
        hint: 'The customer can read this.',
        missing: 'Tell the customer why.',
        submitLabel: 'Cancel complaint',
        destructive: true,
      }}
      allowed={complaint.allowed_actions.includes('cancel_as_admin')}
      action={useCancelAsAdmin(complaint.complaint_id)}
      input={(reason_text) => ({
        reason_code: 'admin_decision' as const,
        reason_text,
        expected_version: complaint.version,
      })}
      onDone={() => void toast.success(`${reference} is cancelled.`)}
      onClose={onClose}
    />
  )
}

const UNKNOWN = ''
const priorities = Object.entries(PRIORITIES)
const severities = Object.entries(SEVERITIES)

export function UpdateDialog({ complaint, onClose }: DialogProps) {
  // As it was when the person began. Only what they changed is sent, so a value that somebody
  // else changed in the meantime is not put back.
  const [before] = useState(() => ({
    priority: complaint.priority ?? UNKNOWN,
    severity: complaint.severity ?? UNKNOWN,
  }))
  const [schema] = useState(() =>
    z
      .object({ priority: z.string(), severity: z.string() })
      .refine(
        ({ priority, severity }) => priority !== before.priority || severity !== before.severity,
        { message: 'Change something first.', path: ['priority'] },
      ),
  )
  const { form, submit, error, isPending } = useActionForm({
    schema,
    defaultValues: before,
    action: useUpdateComplaint(complaint.complaint_id),
    input: ({ priority, severity }) => ({
      expected_version: complaint.version,
      ...(priority !== before.priority && { priority: priority as keyof typeof PRIORITIES }),
      ...(severity !== before.severity && { severity: severity as keyof typeof SEVERITIES }),
    }),
    onDone: () => {
      toast.success(`${complaint.display_reference} was changed.`)
      onClose()
    },
  })
  const { errors } = form.formState
  return (
    <FormDialog
      title={`Change ${complaint.display_reference}`}
      submitLabel="Save"
      allowed={complaint.allowed_actions.includes('update')}
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      <Field
        label="Priority"
        hint="Only for your team. The customer does not see it."
        error={errors.priority?.message}
      >
        {(control) => (
          <NativeSelect {...control} {...form.register('priority')}>
            {priorities.map(([value, { label }]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </NativeSelect>
        )}
      </Field>
      <Field
        label="How bad is it?"
        hint="The customer sees this. It does not change the priority."
        error={errors.severity?.message}
      >
        {(control) => (
          <NativeSelect {...control} {...form.register('severity')}>
            {before.severity === UNKNOWN && <option value={UNKNOWN}>Not known</option>}
            {severities.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </NativeSelect>
        )}
      </Field>
    </FormDialog>
  )
}

const duplicateSchema = z.object({
  original: z.string().min(1, 'Choose the complaint that goes on.'),
  reason: optionalText(MAX_REASON),
})

export function DuplicateDialog({ complaint, onClose }: DialogProps) {
  const reference = complaint.display_reference
  const [text, setText] = useState('')
  const [chosen, setChosen] = useState<ListedComplaint | null>(null)
  const originals = usePossibleOriginals(complaint.complaint_id, text)
  const { form, submit, error, isPending } = useActionForm({
    schema: duplicateSchema,
    defaultValues: { original: '', reason: '' },
    action: useCancelAsAdmin(complaint.complaint_id),
    input: ({ original, reason }) => ({
      reason_code: 'duplicate' as const,
      duplicate_of_complaint_id: original,
      reason_text: reason.trim() || null,
      expected_version: complaint.version,
    }),
    fieldNames: { duplicate_of_complaint_id: 'original', reason_text: 'reason' },
    onDone: () => {
      toast.success(`${reference} is closed. The work goes on in ${chosen?.display_reference}.`)
      onClose()
    },
  })
  const { field, fieldState } = useController({ control: form.control, name: 'original' })
  const option = (item: ListedComplaint, index: number) => (
    <Choice
      key={item.complaint_id}
      // The first one, so an error can move the focus to this question.
      ref={index === 0 ? field.ref : undefined}
      name={field.name}
      value={item.complaint_id}
      title={`${item.display_reference} · ${STATUS[item.status].label}`}
      detail={[item.asset_type, formatDate(item.created_at), item.description]
        .filter(Boolean)
        .join(' · ')}
      checked={field.value === item.complaint_id}
      onChange={() => {
        setChosen(item)
        field.onChange(item.complaint_id)
      }}
      onBlur={field.onBlur}
    />
  )
  return (
    <FormDialog
      title={`${reference} is a duplicate`}
      description={`${reference} is cancelled, and its customer is sent to the complaint that you choose.`}
      submitLabel="Mark as duplicate"
      destructive
      allowed={complaint.allowed_actions.includes('mark_duplicate')}
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      <SearchField label="Search by number or words" value={text} onChange={setText} />
      <ChoiceField label="Which complaint goes on?" error={fieldState.error?.message}>
        {/* What was chosen stays on the screen, whatever the search finds. */}
        {chosen && option(chosen, 0)}
        <QueryState
          query={originals}
          loading={<LoadingState rows={2} />}
          isEmpty={(items) => items.length === 0}
          empty={
            <p className="py-2 text-muted-foreground">
              {text
                ? `Nothing was found for “${text}”.`
                : 'This customer has no other complaint that it could belong to.'}
            </p>
          }
        >
          {(items) => (
            <>
              {items
                .filter(({ complaint_id }) => complaint_id !== chosen?.complaint_id)
                .map((item, index) => option(item, chosen ? index + 1 : index))}
              <LoadMore query={originals} label="Show more complaints" />
            </>
          )}
        </QueryState>
      </ChoiceField>
      <Field
        label="Message to the customer"
        hint="The customer can read this."
        optional
        error={form.formState.errors.reason?.message}
      >
        {(control) => <Textarea {...control} {...form.register('reason')} />}
      </Field>
    </FormDialog>
  )
}

interface WithdrawDialogProps {
  question: Question
  allowed: boolean
  onClose: () => void
}

export function WithdrawDialog({ question, allowed, onClose }: WithdrawDialogProps) {
  const asksCustomer = question.kind === 'complaint_clarification'
  return (
    <TextDialog
      words={{
        title: 'Withdraw the question?',
        description: asksCustomer
          ? 'The complaint comes back for a decision, without the answer.'
          : 'The technician no longer has to answer it.',
        label: 'Why?',
        hint: 'Saved in the audit log. The customer does not see it.',
        missing: 'Say why the answer is not needed.',
        submitLabel: 'Withdraw question',
      }}
      max={MAX_AUDIT_REASON}
      allowed={allowed}
      action={useWithdrawQuestion(question.id)}
      input={(reason) => ({ reason })}
      onDone={() => void toast.success('The question was withdrawn.')}
      onClose={onClose}
    >
      <blockquote className="border-l-2 pl-3 wrap-anywhere whitespace-pre-wrap">
        {question.prompt}
      </blockquote>
    </TextDialog>
  )
}
