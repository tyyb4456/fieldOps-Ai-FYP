import { useState } from 'react'
import { Check } from 'lucide-react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { Attention } from '@/components/attention'
import { DateOnly, DateTime } from '@/components/date-time'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { History } from '@/features/complaints/history'
import { Journey } from '@/features/complaints/journey'
import { Notes, Problem } from '@/features/complaints/problem'
import type { Complaint } from '@/features/complaints/queries'
import { Related } from '@/features/complaints/related'
import { OpenChatButton } from '@/features/conversations/open-chat-button'
import { AddFilesDialog } from '@/features/files/add-files-dialog'
import { FilesSection } from '@/features/files/saved-files'
import { AnswerDialog } from '@/features/questions/answer-dialog'
import type { Question } from '@/features/questions/use-answer'
import { CompletionReports } from '@/features/reports/completion-report'
import type { Schemas } from '@/lib/api/client'
import { messageOf, type ApiError } from '@/lib/api/errors'
import { complaintPath, reportPath } from './paths'
import { CancelDialog, NoteDialog, NotFixedDialog, ReopenDialog } from './dialogs'
import { useResolve } from './queries'
import { CLOSED_BY, happened, STATUS, who } from './words'

type Open = 'note' | 'files' | 'cancel' | 'reopen' | 'not_fixed' | Question | null

/** Someone can have other roles too. Here they only answer as a customer. */
const questionsOf = (complaint: Complaint) =>
  complaint.information_requests.filter(
    ({ kind, allowed_actions }) =>
      kind === 'complaint_clarification' && allowed_actions.includes('answer'),
  )

export function ComplaintDetail({ complaint }: { complaint: Complaint }) {
  // Not derived from what is allowed: a dialog stays open when somebody else was faster.
  const [open, setOpen] = useState<Open>(null)
  const close = () => setOpen(null)
  const can = (action: Schemas['ComplaintAction']) => complaint.allowed_actions.includes(action)
  const questions = questionsOf(complaint)
  const { status, confirmation_due_at, reopen_deadline } = complaint

  return (
    <div className="flex flex-col gap-8">
      <Journey complaint={complaint}>
        {status === 'completed' && complaint.closed_by === 'customer' && <AllGood />}
        <StatusBadge {...STATUS[status]} />
        <p>
          {status === 'completed' && complaint.closed_by
            ? CLOSED_BY[complaint.closed_by]
            : STATUS[status].text}
        </p>
        <Cancelled complaint={complaint} />
      </Journey>

      {can('confirm_resolution') && (
        <Attention title="Is it fixed?">
          <IsItFixed complaint={complaint} onNo={() => setOpen('not_fixed')} />
          {confirmation_due_at && (
            <p className="text-sm">
              If we don’t hear from you, we will close this on <DateOnly at={confirmation_due_at} />
              .
            </p>
          )}
        </Attention>
      )}
      {questions.map((question) => (
        <Attention key={question.id} title="We have a question">
          <p className="wrap-anywhere whitespace-pre-wrap">{question.prompt}</p>
          <Button onClick={() => setOpen(question)}>Answer</Button>
        </Attention>
      ))}
      <CancellationRequest request={complaint.cancellation_request} />

      <CompletionReports
        complaintId={complaint.complaint_id}
        title="What we did"
        footer={({ report_id }) => (
          <Button asChild variant="outline" className="sm:self-start">
            <Link to={reportPath(complaint.complaint_id, report_id)}>Open to print or save</Link>
          </Button>
        )}
      />
      <Problem complaint={complaint} />
      <Related related={complaint.related} pathTo={complaintPath} statuses={STATUS} />
      <Notes notes={complaint.notes} />
      {/* What the technician shared is with the report. */}
      <FilesSection complaintId={complaint.complaint_id} showBy={false} only="customer" />

      <div className="flex flex-col gap-3 not-has-[button,a]:hidden">
        <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
          <OpenChatButton
            area="customer"
            about={{ complaintId: complaint.complaint_id }}
            variant="outline"
          >
            Chat about this complaint
          </OpenChatButton>
          {can('add_note') && (
            <Button variant="outline" onClick={() => setOpen('note')}>
              Add details
            </Button>
          )}
          {can('add_files') && (
            <Button variant="outline" onClick={() => setOpen('files')}>
              Add photos and files
            </Button>
          )}
          {can('reopen') && <Button onClick={() => setOpen('reopen')}>Reopen</Button>}
          {can('report_again') && (
            <Button asChild>
              <Link to={`/customer/complaints/new?follow_up=${complaint.complaint_id}`}>
                Report it again
              </Link>
            </Button>
          )}
          {(can('cancel') || can('ask_to_cancel')) && (
            <Button variant="destructive" onClick={() => setOpen('cancel')}>
              {can('ask_to_cancel') ? 'Ask to cancel' : 'Cancel complaint'}
            </Button>
          )}
        </div>
        {can('reopen') && reopen_deadline && (
          <p className="text-sm text-muted-foreground">
            You can reopen it until <DateTime at={reopen_deadline} />.
          </p>
        )}
      </div>

      <History complaintId={complaint.complaint_id} happened={happened} who={who} />

      {open === 'note' && <NoteDialog complaint={complaint} onClose={close} />}
      {open === 'files' && (
        <AddFilesDialog
          target={{ complaintId: complaint.complaint_id }}
          title={`Photos and files for ${complaint.display_reference}`}
          description="Our team and the technician can see them."
          allowed={can('add_files')}
          onClose={close}
        />
      )}
      {open === 'cancel' && <CancelDialog complaint={complaint} onClose={close} />}
      {open === 'reopen' && <ReopenDialog complaint={complaint} onClose={close} />}
      {open === 'not_fixed' && <NotFixedDialog complaint={complaint} onClose={close} />}
      {typeof open === 'object' && open && (
        <AnswerDialog
          question={open}
          allowed={questions.some(({ id }) => id === open.id)}
          onClose={close}
          onDone={() => {
            toast.success('Thank you. Our team has your answer.')
            close()
          }}
        />
      )}
    </div>
  )
}

/** The good end: the customer said so. The pipe fills at the same moment. */
const AllGood = () => (
  <p className="flex items-center gap-2 font-heading text-xl font-semibold">
    <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-success text-success-foreground duration-500 motion-safe:animate-in motion-safe:zoom-in-50">
      <Check aria-hidden className="size-5" strokeWidth={3} />
    </span>
    Good to hear!
  </p>
)

function IsItFixed({ complaint, onNo }: { complaint: Complaint; onNo: () => void }) {
  const resolve = useResolve()
  // Not the callbacks of `mutate`: they are lost when this question is gone.
  const confirm = () =>
    void resolve
      .mutateAsync({
        complaintId: complaint.complaint_id,
        body: { outcome: 'fixed', expected_version: complaint.version },
      })
      .then(
        () => {
          toast.success('Thank you. The complaint is completed.')
          document.getElementById('content')?.focus()
        },
        // As a toast: after a conflict this question may be gone.
        (error: ApiError) => void toast.error(messageOf(error)),
      )
  return (
    <div className="flex w-full flex-col gap-2 sm:w-auto sm:flex-row">
      <Button disabled={resolve.isPending} onClick={confirm}>
        {resolve.isPending ? 'Sending…' : 'Yes, it’s fixed'}
      </Button>
      <Button variant="outline" disabled={resolve.isPending} onClick={onNo}>
        No, still a problem
      </Button>
    </div>
  )
}

function Cancelled({ complaint }: { complaint: Complaint }) {
  const original = complaint.related.duplicate_of
  return (
    <>
      {original && (
        <p>
          We go on with it in{' '}
          <Link className="font-medium underline" to={complaintPath(original.complaint_id)}>
            {original.display_reference}
          </Link>
          , because it is the same problem.
        </p>
      )}
      {complaint.cancel_reason_text && (
        <p className="wrap-anywhere whitespace-pre-wrap">Reason: {complaint.cancel_reason_text}</p>
      )}
    </>
  )
}

function CancellationRequest({ request }: { request: Complaint['cancellation_request'] }) {
  // Accepted: the complaint is cancelled, and the page says so already.
  if (!request || request.status === 'approved') return null
  const waits = request.status === 'pending'
  return (
    <section aria-label="Your request to cancel" className="rounded-2xl border bg-card p-4">
      <p className="font-medium">
        {waits ? 'You asked to cancel this' : 'Your request to cancel was not carried out'}
      </p>
      <p className="text-sm text-muted-foreground">
        <DateTime at={request.requested_at} />
        {waits && ' · Our team decides. The work goes on until then.'}
      </p>
      {request.reason && (
        <p className="mt-2 wrap-anywhere whitespace-pre-wrap">You wrote: {request.reason}</p>
      )}
      {request.answer && (
        <p className="mt-2 wrap-anywhere whitespace-pre-wrap">Answer: {request.answer}</p>
      )}
    </section>
  )
}
