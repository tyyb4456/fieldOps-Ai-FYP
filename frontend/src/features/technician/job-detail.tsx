import { DateTime } from '@/components/date-time'
import { Facts, type Fact } from '@/components/facts'
import { Section } from '@/components/section'
import { Button } from '@/components/ui/button'
import { Journey } from '@/features/complaints/journey'
import { Notes, Problem } from '@/features/complaints/problem'
import { staffFacts } from '@/features/complaints/staff-facts'
import { OpenChatButton } from '@/features/conversations/open-chat-button'
import { FilesSection } from '@/features/files/saved-files'
import { Investigation } from '@/features/work-orders/investigation'
import type { WorkOrder } from '@/features/work-orders/queries'
import {
  EarlierBlockers,
  Reports,
  RequiredSkills,
  WorkUpdates,
} from '@/features/work-orders/report'
import { Blocker } from './blocker'
import { NextStep } from './next-step'
import type { JobDialog } from './questions'

interface JobDetailProps {
  job: WorkOrder
  onOpen: (dialog: JobDialog) => void
}

export function JobDetail({ job, onOpen }: JobDetailProps) {
  const { complaint, instructions, required_skills, updates, reports, investigation } = job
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
        <Journey complaint={complaint}>
          <p className="font-heading text-xl leading-snug font-semibold wrap-anywhere">
            {[complaint.account_name, complaint.asset?.site_address, complaint.asset?.location]
              .filter(Boolean)
              .join(' · ')}
          </p>
        </Journey>
        <NextStep job={job} onOpen={onOpen} />
        <Blocker job={job} onOpen={onOpen} />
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
      {/* Without findings it only repeats this page. */}
      {investigation?.status === 'completed' && (
        <Investigation
          report={investigation}
          note="Advice from before your visit, made automatically. It can be wrong: check it on site."
        />
      )}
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
      {job.earlier_blockers.length > 0 && (
        <Section title="Could not go on before">
          <EarlierBlockers blockers={job.earlier_blockers} />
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
