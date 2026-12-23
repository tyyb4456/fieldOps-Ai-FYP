import { useState } from 'react'
import { toast } from 'sonner'
import { Attention } from '@/components/attention'
import { DateTime } from '@/components/date-time'
import { Facts, type Fact } from '@/components/facts'
import { TextDialog } from '@/components/forms/text-dialog'
import { useSeenVersion } from '@/components/forms/use-seen-version'
import { Section } from '@/components/section'
import { QueryState } from '@/components/states'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { useWorkOrder, type WorkOrder } from '@/features/work-orders/queries'
import {
  BlockerText,
  EarlierBlockers,
  Reports,
  RequiredSkills,
  WorkUpdates,
} from '@/features/work-orders/report'
import { skillName, WORK_STATUS } from '@/features/work-orders/words'
import { useRelease, useSetRequiredSkills } from './queries'
import { SkillNeedsDialog, type Need } from './skill-needs'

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
      {workOrder.blocker && (
        <Attention title="The technician cannot go on">
          <BlockerText blocker={workOrder.blocker} />
        </Attention>
      )}
      <Facts facts={facts} />
      <div className="flex flex-col gap-2 empty:hidden sm:flex-row sm:flex-wrap">
        <EditSkillsButton workOrder={workOrder} />
        <ReleaseButton workOrder={workOrder} />
      </div>
      {updates.length > 0 && (
        <div className="flex flex-col gap-3">
          <h3 className="font-medium">During the work</h3>
          <WorkUpdates updates={updates} />
        </div>
      )}
      {workOrder.earlier_blockers.length > 0 && (
        <div className="flex flex-col gap-3">
          <h3 className="font-medium">Could not go on before</h3>
          <EarlierBlockers blockers={workOrder.earlier_blockers} />
        </div>
      )}
      {reports.length > 0 && <Reports reports={reports} />}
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

/** Which skills the job needs, as long as nobody has it. */
export function EditSkillsButton({ workOrder }: { workOrder: WorkOrder }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      {workOrder.allowed_actions.includes('edit_required_skills') && (
        <Button variant="outline" onClick={() => setOpen(true)}>
          Edit required skills
        </Button>
      )}
      {open && <EditSkillsDialog workOrder={workOrder} onClose={() => setOpen(false)} />}
    </>
  )
}

const needsOf = ({ required_skills }: WorkOrder): Need[] =>
  required_skills.map(({ skill_id, code, requirement }) => ({
    id: skill_id,
    name: skillName(code),
    requirement,
  }))

function EditSkillsDialog({ workOrder, onClose }: { workOrder: WorkOrder; onClose: () => void }) {
  const seen = useSeenVersion(workOrder.version)
  return (
    <SkillNeedsDialog
      title={`Skills for ${workOrder.display_reference}`}
      description="Only for this job. After that, the list of technicians is made again."
      needs={needsOf(workOrder)}
      latest={seen.hasChanged ? needsOf(workOrder) : undefined}
      seen={seen}
      allowed={workOrder.allowed_actions.includes('edit_required_skills')}
      action={useSetRequiredSkills(workOrder.work_order_id)}
      onDone={() =>
        void toast.success('The skills were saved. The technicians were checked again.')
      }
      onClose={onClose}
    />
  )
}
