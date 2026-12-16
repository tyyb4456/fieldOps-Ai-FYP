import { DateTime } from '@/components/date-time'
import { Facts, type Fact } from '@/components/facts'
import { Section } from '@/components/section'
import { Button } from '@/components/ui/button'
import { Notes, Problem } from '@/features/complaints/problem'
import { staffFacts } from '@/features/complaints/staff-facts'
import { OpenChatButton } from '@/features/conversations/open-chat-button'
import { FilesSection } from '@/features/files/saved-files'
import type { WorkOrder } from '@/features/work-orders/queries'
import { Reports, RequiredSkills, WorkUpdates } from '@/features/work-orders/report'
import { NextStep } from './next-step'
import type { JobDialog } from './questions'

interface JobDetailProps {
  job: WorkOrder
  onOpen: (dialog: JobDialog) => void
}

export function JobDetail({ job, onOpen }: JobDetailProps) {
  const { complaint, instructions, required_skills, updates, reports } = job
  const times = [
    ['Planned start', job.scheduled_start],
    ['Planned end', job.scheduled_end],
    ['Started', job.started_at],
    ['Finished', job.completed_at],
  ] as const
  const facts: Fact[] = [
    { label: 'Complaint', value: complaint.display_reference },
    { label: 'Skills needed', value: <RequiredSkills skills={required_skills} /> },
    ...times.flatMap(([label, at]) => (at ? [{ label, value: <DateTime at={at} /> }] : [])),
  ]
  return (
    <div className="flex flex-col gap-8">
      <div className="flex flex-col gap-3">
        <NextStep job={job} onOpen={onOpen} />
        <OpenChatButton
          area="technician"
          about={{ workOrderId: job.work_order_id }}
          variant="outline"
        >
          Ask about this job
        </OpenChatButton>
      </div>
      {instructions && (
        <Section title="Instructions">
          <p className="wrap-anywhere whitespace-pre-wrap">{instructions}</p>
        </Section>
      )}
      <Problem complaint={complaint} more={staffFacts(complaint)} />
      <Notes notes={complaint.notes} />
      <FilesSection
        complaintId={complaint.complaint_id}
        action={
          job.allowed_actions.includes('add_files') && (
            <Button variant="outline" onClick={() => onOpen({ kind: 'files' })}>
              Add photos and files
            </Button>
          )
        }
      />
      {updates.length > 0 && (
        <Section title="During the work">
          <WorkUpdates updates={updates} />
        </Section>
      )}
      {reports.length > 0 && (
        <Section title="What was reported">
          <Reports reports={reports} />
        </Section>
      )}
      <Section title="The job">
        <Facts facts={facts} />
      </Section>
    </div>
  )
}
