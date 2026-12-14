/** The statuses in words for a customer. Nothing about how the organization works inside. */

import type { StatusWords } from '@/components/status-badge'
import type { Schemas } from '@/lib/api/client'

type Status = Schemas['ComplaintStatus']

export const STATUS: Record<Status, StatusWords & { text: string }> = {
  pending_admin_review: {
    label: 'Being checked',
    tone: 'neutral',
    text: 'Our team is looking at it.',
  },
  awaiting_customer_info: {
    label: 'Needs your answer',
    tone: 'attention',
    text: 'We have a question before we can go on.',
  },
  rejected: {
    label: 'Not accepted',
    tone: 'ended',
    text: 'We will not work on this. The history says why.',
  },
  approved: { label: 'Accepted', tone: 'neutral', text: 'We are preparing the work.' },
  investigation_in_progress: {
    label: 'Being prepared',
    tone: 'neutral',
    text: 'We are preparing the work.',
  },
  pending_assignment_approval: {
    label: 'Finding a technician',
    tone: 'neutral',
    text: 'We are choosing a technician for this job.',
  },
  assigned: {
    label: 'Technician assigned',
    tone: 'neutral',
    text: 'A technician has the job and will start soon.',
  },
  in_progress: { label: 'In progress', tone: 'neutral', text: 'A technician is working on it.' },
  awaiting_completion_details: {
    label: 'Checking the work',
    tone: 'neutral',
    text: 'The technician has sent a report, and some details are still missing.',
  },
  pending_report_review: {
    label: 'Checking the work',
    tone: 'neutral',
    text: 'The technician has sent a report, and our team is checking it.',
  },
  awaiting_customer_confirmation: {
    label: 'Is it fixed?',
    tone: 'attention',
    text: 'The work is done. Please tell us whether the problem is gone.',
  },
  completed: { label: 'Completed', tone: 'success', text: 'This is finished.' },
  cancelled: { label: 'Cancelled', tone: 'ended', text: 'Nobody works on this any more.' },
}

export const CLOSED_BY: Record<Schemas['ClosedBy'], string> = {
  customer: 'You told us that the problem is fixed.',
  system_timeout: 'We closed it because we did not hear from you.',
  admin: 'Our team decided that this is finished. The history says why.',
}

export const MATCHES: Record<Schemas['MatchReason'], string> = {
  open_same_asset: 'We are already working on this equipment.',
  awaiting_confirmation_same_asset: 'We fixed something here and wait for your answer.',
  recently_completed_same_asset: 'We finished work on this equipment a short time ago.',
}

/** What happened, for one line of the history. */
export function happened({ previous_status, status, by }: Schemas['TimelineItem']): string {
  switch (status) {
    case 'pending_admin_review':
      if (previous_status === null) return 'Problem reported'
      if (previous_status === 'awaiting_customer_info') {
        return by === 'customer' ? 'Question answered' : 'Question withdrawn'
      }
      return 'Reported as not fixed'
    case 'awaiting_customer_info':
      return 'We asked a question'
    case 'awaiting_customer_confirmation':
      return 'We asked whether it is fixed'
    case 'completed':
      if (by === 'customer') return 'Confirmed as fixed'
      return by === 'system' ? 'Closed without an answer' : 'Closed by our team'
    default:
      return STATUS[status].label
  }
}

/** Never a name of the staff, also when this person is an admin as well. */
export function who({ by, actor_name }: Schemas['TimelineItem']) {
  if (by === 'staff') return 'Our team'
  if (by === 'system') return 'Automatically'
  return actor_name ?? 'Customer'
}
