import { useState } from 'react'
import { toast } from 'sonner'
import { DateTime } from '@/components/date-time'
import { Facts, type Fact } from '@/components/facts'
import { TextDialog } from '@/components/forms/text-dialog'
import { Section } from '@/components/section'
import { QueryState } from '@/components/states'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { useWorkOrder, type WorkOrder } from '@/features/work-orders/queries'
import { Report, RequiredSkills, WorkUpdates } from '@/features/work-orders/report'
import { WORK_STATUS } from '@/features/work-orders/words'
import { useRelease } from './queries'

/** One job with its technician, reports and updates. */
export function WorkOrderPanel({ id, reference }: { id: string; reference: string }) {
  const query = useWorkOrder(id)
  return (
    <Section title={`Work order ${reference}`}>
      <QueryState query={query}>{(workOrder) => <Details workOrder={workOrder} />}</QueryState>
    </Section>
  )
}

function Details({ workOrder }: { workOrder: WorkOrder }) {
  const { assignment, assignment_history, required_skills, reports, updates } = workOrder
  // `assignment` is who has the job now. After the end, the history still knows who did it.
  const current = assignment ?? assignment_history.find(({ status }) => status === 'completed')
  const earlier = assignment_history
    .filter(({ assignment_id }) => assignment_id !== current?.assignment_id)
    .map(({ technician_name }) => technician_name)
  const { started_at, completed_at } = workOrder
  const facts: Fact[] = [
    { label: 'Status', value: <StatusBadge {...WORK_STATUS[workOrder.status]} /> },
    { label: 'Technician', value: current?.technician_name ?? 'Nobody' },
    ...(earlier.length > 0 ? [{ label: 'Had it before', value: earlier.join(', ') }] : []),
    { label: 'Skills needed', value: <RequiredSkills skills={required_skills} /> },
    ...(started_at ? [{ label: 'Started', value: <DateTime at={started_at} /> }] : []),
    ...(completed_at ? [{ label: 'Finished', value: <DateTime at={completed_at} /> }] : []),
  ]
  return (
    <div className="flex flex-col gap-4">
      <Facts facts={facts} />
      <ReleaseButton workOrder={workOrder} />
      {updates.length > 0 && (
        <div className="flex flex-col gap-3">
          <h3 className="font-medium">During the work</h3>
          <WorkUpdates updates={updates} />
        </div>
      )}
      {reports.toReversed().map((report) => (
        <div key={report.submission_id} className="flex flex-col gap-3">
          <h3 className="font-medium">
            {reports.length > 1 ? `Report, version ${report.version}` : 'Report'}
          </h3>
          <Report report={report} />
        </div>
      ))}
    </div>
  )
}

/** Takes the job away from its technician, when the backend allows it. */
export function ReleaseButton({ workOrder }: { workOrder: WorkOrder }) {
  const [open, setOpen] = useState(false)
  const name = workOrder.assignment?.technician_name ?? 'the technician'
  const allowed = workOrder.allowed_actions.includes('release')
  return (
    <>
      {allowed && (
        <Button variant="outline" className="sm:self-start" onClick={() => setOpen(true)}>
          Take the job from {name}
        </Button>
      )}
      {open && <ReleaseDialog {...{ workOrder, name, allowed }} onClose={() => setOpen(false)} />}
    </>
  )
}

interface ReleaseDialogProps {
  workOrder: WorkOrder
  name: string
  allowed: boolean
  onClose: () => void
}

function ReleaseDialog({ workOrder, name: current, allowed, onClose }: ReleaseDialogProps) {
  // After it was saved, nobody has the job. The dialog still says who it was.
  const [name] = useState(current)
  return (
    <TextDialog
      words={{
        title: `Take the job from ${name}?`,
        description: 'You choose somebody else after that. What was done so far stays.',
        label: 'Why?',
        hint: 'Saved in the audit log. Customers and technicians do not see it.',
        missing: 'Say why somebody else should do it.',
        submitLabel: 'Take the job away',
        destructive: true,
      }}
      allowed={allowed}
      action={useRelease(workOrder.work_order_id)}
      input={(reason) => ({ reason, expected_version: workOrder.version })}
      onDone={() =>
        void toast.success(`${name} no longer has the job. The next step runs in the background.`)
      }
      onClose={onClose}
    />
  )
}
