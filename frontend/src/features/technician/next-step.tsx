import type { ReactNode } from 'react'
import { toast } from 'sonner'
import { Attention } from '@/components/attention'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import type { WorkOrder } from '@/features/work-orders/queries'
import { messageOf } from '@/lib/api/errors'
import { useStart } from './queries'
import { questionsOf, type JobDialog } from './questions'
import { JOB_STATUS, QUESTIONS } from './words'

const TEXTS: Record<WorkOrder['status'], string> = {
  created: 'Nobody has this job at the moment.',
  // Seen by an admin who looks at the job of somebody else. The technician can start it.
  assigned: 'The work has not started yet.',
  in_progress: 'Write down what you see and do. When you are done, send the report.',
  awaiting_completion_details: 'Something is missing in the report.',
  pending_report_review: 'Our team checks the report. If something is missing, it comes back here.',
  completed: 'This job is done. There is nothing left to do.',
  cancelled: 'This job was cancelled. Nobody works on it any more.',
}

const Buttons = ({ children }: { children: ReactNode }) => (
  <div className="flex w-full flex-col gap-2 empty:hidden sm:w-auto sm:flex-row">{children}</div>
)

interface NextStepProps {
  job: WorkOrder
  onOpen: (dialog: JobDialog) => void
}

/** The one thing to do now, at the top of the job. */
export function NextStep({ job, onOpen }: NextStepProps) {
  const { status, allowed_actions } = job
  const canReport = allowed_actions.includes('submit_completion')
  const questions = questionsOf(job)
  const update = allowed_actions.includes('add_update') && (
    <>
      <Button variant="outline" onClick={() => onOpen({ kind: 'update' })}>
        Add an update
      </Button>
      <Button variant="outline" onClick={() => onOpen({ kind: 'part' })}>
        Add a part
      </Button>
    </>
  )

  if (allowed_actions.includes('start')) return <Start job={job} />

  if (questions.length > 0) {
    return questions.map((question, index) => (
      <Attention key={question.id} title={QUESTIONS[question.kind]!}>
        <p className="wrap-anywhere whitespace-pre-wrap">{question.prompt}</p>
        <Buttons>
          {question.kind === 'report_correction' && canReport ? (
            // The whole report, so that a wrong entry can be removed too.
            <Button onClick={() => onOpen({ kind: 'report', question })}>Change the report</Button>
          ) : (
            <Button onClick={() => onOpen({ kind: 'answer', question })}>
              Add what is missing
            </Button>
          )}
          {index === 0 && update}
        </Buttons>
      </Attention>
    ))
  }

  if (status === 'awaiting_completion_details' && canReport) {
    return (
      <Attention title="Your report is not complete">
        <p>Add what is missing, and send it again.</p>
        <Buttons>
          <Button onClick={() => onOpen({ kind: 'report' })}>Complete the report</Button>
          {update}
        </Buttons>
      </Attention>
    )
  }

  return (
    <div role="status" className="flex flex-col items-start gap-3 rounded-lg border bg-card p-4">
      <StatusBadge {...JOB_STATUS[status]} />
      <p>{TEXTS[status]}</p>
      <Buttons>
        {canReport && <Button onClick={() => onOpen({ kind: 'report' })}>Finish and report</Button>}
        {update}
      </Buttons>
    </div>
  )
}

function Start({ job }: { job: WorkOrder }) {
  const start = useStart(job.work_order_id)
  const send = () =>
    start.mutate(
      { expected_version: job.version },
      {
        onSuccess: () => {
          toast.success('The work has started.')
          document.getElementById('content')?.focus()
        },
        // As a toast: after a conflict this button may be gone.
        onError: (error) => void toast.error(messageOf(error)),
      },
    )
  return (
    <Attention title="This is a new job for you">
      <p>Start it when you are there. From then on, the customer has to ask us to cancel it.</p>
      <Buttons>
        <Button disabled={start.isPending} onClick={send}>
          {start.isPending ? 'Sending…' : 'Start the work'}
        </Button>
      </Buttons>
    </Attention>
  )
}
