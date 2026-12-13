import { useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { Attention } from '@/components/attention'
import { DateOnly, DateTime } from '@/components/date-time'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import type { Complaint } from '@/features/complaints/queries'
import { assetFacts, SEVERITIES, symptomName, symptomValue } from '@/features/complaints/words'
import { AnswerDialog } from '@/features/questions/answer-dialog'
import type { Question } from '@/features/questions/use-answer'
import type { Schemas } from '@/lib/api/client'
import { messageOf } from '@/lib/api/errors'
import { complaintPath } from './paths'
import { CancelDialog, NoteDialog, NotFixedDialog, ReopenDialog } from './dialogs'
import { History } from './history'
import { useResolve } from './queries'
import { CLOSED_BY, STATUS } from './words'

type Open = 'note' | 'cancel' | 'reopen' | 'not_fixed' | Question | null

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
      <div className="flex flex-col items-start gap-2">
        <StatusBadge {...STATUS[status]} />
        <p>
          {status === 'completed' && complaint.closed_by
            ? CLOSED_BY[complaint.closed_by]
            : STATUS[status].text}
        </p>
        <Cancelled complaint={complaint} />
      </div>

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

      <Facts complaint={complaint} />
      <Related related={complaint.related} />
      <Notes notes={complaint.notes} />

      <div className="flex flex-col gap-3 not-has-[button,a]:hidden">
        <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
          {can('add_note') && (
            <Button variant="outline" onClick={() => setOpen('note')}>
              Add details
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

      <History complaintId={complaint.complaint_id} />

      {open === 'note' && <NoteDialog complaint={complaint} onClose={close} />}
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

function IsItFixed({ complaint, onNo }: { complaint: Complaint; onNo: () => void }) {
  const resolve = useResolve()
  const confirm = () =>
    resolve.mutate(
      {
        complaintId: complaint.complaint_id,
        body: { outcome: 'fixed', expected_version: complaint.version },
      },
      {
        onSuccess: () => {
          toast.success('Thank you. The complaint is completed.')
          document.getElementById('content')?.focus()
        },
        // As a toast: after a conflict this question may be gone.
        onError: (error) => void toast.error(messageOf(error)),
      },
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
    <section aria-label="Your request to cancel" className="rounded-lg border p-4">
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

function Facts({ complaint }: { complaint: Complaint }) {
  const { asset, severity } = complaint
  const facts: [string, ReactNode][] = [
    [
      'Equipment',
      asset ? (
        <>
          {asset.type_name}
          <span className="block text-sm font-normal text-muted-foreground">
            {assetFacts(asset)}
          </span>
        </>
      ) : (
        'Not on the list'
      ),
    ],
    ...(severity ? [['How bad is it?', SEVERITIES[severity]] as [string, ReactNode]] : []),
    ...Object.entries(complaint.symptoms).map(
      ([name, value]) => [symptomName(name), symptomValue(value)] as [string, ReactNode],
    ),
    ['Customer', complaint.account_name],
    [
      'Reported',
      <>
        <DateTime at={complaint.created_at} /> by {complaint.reported_by}
      </>,
    ],
  ]
  return (
    <section aria-labelledby="problem">
      <h2 id="problem" className="mb-3 text-lg font-semibold">
        The problem
      </h2>
      <p className="mb-4 wrap-anywhere whitespace-pre-wrap">{complaint.description}</p>
      <dl className="divide-y rounded-lg border">
        {facts.map(([label, value]) => (
          <div key={label} className="grid gap-x-6 gap-y-1 px-4 py-3 sm:grid-cols-[10rem_1fr]">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="min-w-0 font-medium wrap-anywhere">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  )
}

function Related({ related }: { related: Schemas['Related'] }) {
  const links = [
    ...(related.follow_up_of ? [{ text: 'Follows up', link: related.follow_up_of }] : []),
    ...(related.follow_ups ?? []).map((link) => ({ text: 'Reported again as', link })),
  ]
  if (links.length === 0) return null
  return (
    <section aria-labelledby="related">
      <h2 id="related" className="mb-3 text-lg font-semibold">
        Belongs together
      </h2>
      <ul className="flex flex-col gap-2">
        {links.map(({ text, link }) => (
          <li key={link.complaint_id} className="flex flex-wrap items-center gap-2">
            {text}
            <Link className="font-medium underline" to={complaintPath(link.complaint_id)}>
              {link.display_reference}
            </Link>
            <StatusBadge {...STATUS[link.status]} />
          </li>
        ))}
      </ul>
    </section>
  )
}

function Notes({ notes }: { notes: Complaint['notes'] }) {
  if (notes.length === 0) return null
  return (
    <section aria-labelledby="notes">
      <h2 id="notes" className="mb-3 text-lg font-semibold">
        Added details
      </h2>
      <ul className="flex flex-col gap-3">
        {notes.map((note) => (
          <li key={note.note_id} className="rounded-lg bg-muted p-4">
            <p className="wrap-anywhere whitespace-pre-wrap">{note.body}</p>
            <p className="mt-1 text-sm text-muted-foreground">
              {note.author_name} · <DateTime at={note.created_at} />
            </p>
          </li>
        ))}
      </ul>
    </section>
  )
}
