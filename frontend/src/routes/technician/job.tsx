import { useState } from 'react'
import { Link, useParams } from 'react-router'
import { toast } from 'sonner'
import { Page } from '@/components/layout/page'
import { EmptyState, QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { AddFilesDialog } from '@/features/files/add-files-dialog'
import { AnswerDialog } from '@/features/questions/answer-dialog'
import { BlockerDialog } from '@/features/technician/blocker'
import { JobDetail } from '@/features/technician/job-detail'
import { PartDialog } from '@/features/technician/part-dialog'
import { questionsOf, type JobDialog } from '@/features/technician/questions'
import { ReportDialog } from '@/features/technician/report-dialog'
import { UpdateDialog } from '@/features/technician/update-dialog'
import { useWorkOrder, type WorkOrder } from '@/features/work-orders/queries'
import { QUEUE_INTERVAL } from '@/lib/query/intervals'

export function TechnicianJob() {
  const { jobId = '' } = useParams()
  // Nothing of another job stays open.
  return <JobPage key={jobId} id={jobId} />
}

type Opened = JobDialog & { job: WorkOrder }

function JobPage({ id }: { id: string }) {
  const query = useWorkOrder(id, { refetchInterval: QUEUE_INTERVAL })
  // With the job as it was then. If the job is taken away, the page does not show it any more.
  // But what the person has typed is their own, so the dialog stays.
  const [open, setOpen] = useState<Opened | null>(null)
  const isRefused = query.error !== null && !query.error.isTemporary
  const job = isRefused ? undefined : query.data

  return (
    <Page title={job ? `Job ${job.display_reference}` : 'Job'}>
      {query.error?.status === 404 ? (
        <EmptyState
          title="This is not one of your jobs"
          action={
            <Button asChild variant="outline">
              <Link to="/technician">Go to my jobs</Link>
            </Button>
          }
        >
          If you had it before, it was cancelled or given to somebody else.
        </EmptyState>
      ) : (
        <QueryState query={query}>
          {(current) => (
            <JobDetail job={current} onOpen={(dialog) => setOpen({ ...dialog, job: current })} />
          )}
        </QueryState>
      )}
      {open && <OpenDialog dialog={open} job={job} onClose={() => setOpen(null)} />}
    </Page>
  )
}

interface OpenDialogProps {
  dialog: Opened
  /** As it is now. Undefined: it is not their job any more. */
  job: WorkOrder | undefined
  onClose: () => void
}

function OpenDialog({ dialog, job, onClose }: OpenDialogProps) {
  const shared = { job: job ?? dialog.job, onClose }
  switch (dialog.kind) {
    case 'update':
      return <UpdateDialog {...shared} allowed={!!job?.allowed_actions.includes('add_update')} />
    case 'part':
      return <PartDialog {...shared} allowed={!!job?.allowed_actions.includes('add_update')} />
    case 'blocker':
      return (
        <BlockerDialog {...shared} allowed={!!job?.allowed_actions.includes('report_blocker')} />
      )
    case 'files':
      return (
        <AddFilesDialog
          target={{ workOrderId: shared.job.work_order_id }}
          title={`Photos and files for ${shared.job.display_reference}`}
          description="Our team can see them. The customer cannot."
          allowed={!!job?.allowed_actions.includes('add_files')}
          onClose={onClose}
        />
      )
    case 'report':
      return (
        <ReportDialog
          {...shared}
          question={dialog.question}
          allowed={!!job?.allowed_actions.includes('submit_completion')}
        />
      )
    case 'answer':
      return (
        <AnswerDialog
          question={dialog.question}
          allowed={!!job && questionsOf(job).some(({ id }) => id === dialog.question.id)}
          onClose={onClose}
          onDone={() => {
            toast.success('Your report was sent. Our team checks it.')
            onClose()
          }}
        />
      )
  }
}
