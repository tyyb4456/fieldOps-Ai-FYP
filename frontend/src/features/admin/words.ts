/** The statuses and rules in words for an admin. */

import type { StatusWords } from '@/components/status-badge'
import { skillName } from '@/features/work-orders/words'
import type { Schemas } from '@/lib/api/client'

type Status = Schemas['ComplaintStatus']

/** Amber is only for what waits for the admin. In the order of a complaint's life. */
export const STATUS: Record<Status, StatusWords & { text: string }> = {
  pending_admin_review: {
    label: 'To check',
    tone: 'attention',
    text: 'Someone has to decide whether we work on it.',
  },
  awaiting_customer_info: {
    label: 'Customer was asked',
    tone: 'neutral',
    text: 'The customer has a question to answer. It comes back here after that.',
  },
  approved: { label: 'Approved', tone: 'neutral', text: 'The work is being prepared.' },
  investigation_in_progress: {
    label: 'Being prepared',
    tone: 'neutral',
    text: 'The work is being prepared.',
  },
  pending_assignment_approval: {
    label: 'Needs a technician',
    tone: 'attention',
    text: 'Someone has to choose a technician.',
  },
  assigned: {
    label: 'Assigned',
    tone: 'neutral',
    text: 'The technician has the job and has not started yet.',
  },
  in_progress: { label: 'In progress', tone: 'neutral', text: 'The technician is working on it.' },
  awaiting_completion_details: {
    label: 'Report incomplete',
    tone: 'neutral',
    text: 'The technician was asked for what is missing in the report.',
  },
  pending_report_review: {
    label: 'Report to check',
    tone: 'attention',
    text: 'The technician has sent the report.',
  },
  awaiting_customer_confirmation: {
    label: 'Waits for the customer',
    tone: 'neutral',
    text: 'The customer was asked whether it is fixed.',
  },
  completed: { label: 'Completed', tone: 'success', text: 'This is finished.' },
  rejected: { label: 'Rejected', tone: 'ended', text: 'We do not work on this.' },
  cancelled: { label: 'Cancelled', tone: 'ended', text: 'Nobody works on this any more.' },
}

export const FINISHED: readonly Status[] = ['completed', 'rejected', 'cancelled']

type ReviewType = Schemas['ApprovalType']

/** `filter` is the name in the address of the list, which the API reads too. */
export const REVIEWS: Record<
  ReviewType,
  { title: string; waiting: string; filter: Schemas['ReviewTypeFilter'] }
> = {
  complaint_review: {
    title: 'Check the complaint',
    waiting: 'Complaints to check',
    filter: 'complaint',
  },
  assignment_review: {
    title: 'Choose a technician',
    waiting: 'Technicians to choose',
    filter: 'assignment',
  },
  report_review: { title: 'Check the report', waiting: 'Reports to check', filter: 'report' },
  cancellation_request: {
    title: 'Request to cancel',
    waiting: 'Requests to cancel',
    filter: 'cancellation_request',
  },
}

export const REVIEW_TYPES = Object.keys(REVIEWS) as ReviewType[]

export const DECIDED: Record<Schemas['Decision'], string> = {
  approve: 'Approved',
  reject: 'Rejected',
  request_changes: 'Sent back with a question',
}

export const CLOSED_BY: Record<Schemas['ClosedBy'], string> = {
  customer: 'The customer said that the problem is fixed.',
  system_timeout: 'It was closed because the customer did not answer in time.',
  admin: 'An admin decided that it is finished.',
}

export const PROFICIENCIES: Record<Schemas['Proficiency'], string> = {
  basic: 'basic',
  qualified: 'qualified',
  expert: 'expert',
}

type Technician = Schemas['TechnicianAssessment']

/** A card in the chat has only the reasons, without the number of jobs. */
type NotEligible = Schemas['NotEligibleOut'] &
  Partial<Pick<Technician, 'open_jobs' | 'max_active_jobs'>>

/** Why this person cannot take the job, one sentence for each reason. */
export function whyNot(technician: NotEligible): string[] {
  const names = (codes: string[]) => codes.map(skillName).join(', ')
  return technician.reasons.map((reason) => {
    switch (reason) {
      case 'technician_inactive':
        return 'Does not take jobs at the moment.'
      case 'account_not_active':
        return 'Cannot sign in, so they would not see the job.'
      case 'missing_skill':
        return `Does not have this skill: ${names(technician.missing_skills)}.`
      case 'expired_skill':
        return `The certificate has expired: ${names(technician.expired_skills)}.`
      case 'region_not_covered':
        return 'Does not work in this region.'
      case 'no_work_hours':
        return 'Has no working hours in the system yet.'
      case 'outside_work_hours':
        return 'Does not work at the planned time.'
      case 'on_time_off':
        return 'Has time off.'
      case 'job_cap_reached':
        return technician.open_jobs === undefined
          ? 'Has enough jobs already.'
          : `Has enough jobs already (${jobs(technician)}).`
      case 'excluded':
        return 'Was ruled out for this job.'
    }
  })
}

export const jobs = ({
  open_jobs,
  max_active_jobs,
}: Partial<Pick<Technician, 'open_jobs' | 'max_active_jobs'>>) =>
  max_active_jobs == null ? `${open_jobs}` : `${open_jobs} of ${max_active_jobs}`

const plural = (count: number, one: string, many: string) => (count === 1 ? one : many)

/** Why this person is placed where they are. Only facts that the backend counted. */
export function whyRanked(technician: Technician): string[] {
  return technician.rank_reasons.map(({ code, count }) => {
    const n = count ?? 0
    switch (code) {
      case 'expert_skills':
        return `Expert in ${n} required ${plural(n, 'skill', 'skills')}`
      case 'preferred_skills':
        return `Has ${n} good-to-have ${plural(n, 'skill', 'skills')}`
      case 'open_jobs':
        return n === 0 ? 'No open jobs' : `${n} open ${plural(n, 'job', 'jobs')}`
      case 'free_now':
        return 'Working now'
    }
  })
}

export const INVESTIGATION: Record<Schemas['InvestigationStatus'], string> = {
  plain: 'Facts only',
  completed: 'Investigated',
  unavailable: 'Not available',
}

export const CONFIDENCE: Record<Schemas['Confidence'], string> = {
  low: 'Low confidence',
  medium: 'Medium confidence',
  high: 'High confidence',
}

export const JOB_WARNINGS: Record<Schemas['RequirementWarning'], string> = {
  no_required_skills:
    'This job asks for no skill, so almost everyone looks suitable. Check it yourself.',
  no_region: 'The place of this job is not known, so nobody was left out because of the region.',
}

type Entry = Schemas['TimelineItem']

/** What happened, for one line of the history. */
export function happened({ previous_status, status, by }: Entry): string {
  switch (status) {
    case 'pending_admin_review':
      if (previous_status === null) return 'Complaint reported'
      if (previous_status !== 'awaiting_customer_info') return 'Customer says it is not fixed'
      return by === 'customer' ? 'Customer answered' : 'Question withdrawn'
    case 'awaiting_customer_info':
      return 'Customer was asked'
    case 'investigation_in_progress':
      if (previous_status === 'approved') return 'Work order created'
      return previous_status === 'pending_assignment_approval'
        ? 'No technician chosen'
        : 'Technician released'
    case 'pending_assignment_approval':
      return 'Technicians compared'
    case 'assigned':
      return 'Technician chosen'
    case 'in_progress':
      return previous_status === 'assigned' ? 'Work started' : 'Report sent back'
    case 'awaiting_completion_details':
      return 'Report was incomplete'
    case 'pending_report_review':
      return 'Report sent'
    case 'awaiting_customer_confirmation':
      return 'Customer was asked whether it is fixed'
    case 'completed':
      if (by === 'customer') return 'Customer confirmed that it is fixed'
      return by === 'system' ? 'Closed without an answer' : 'Closed by an admin'
    default:
      return STATUS[status].label
  }
}

export const who = ({ by, actor_name }: Entry) =>
  by === 'system' ? 'Automatically' : (actor_name ?? 'Unknown')
