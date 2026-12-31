import type { Schemas } from '@/lib/api/client'

/** The way of every repair, in words that all roles may read. */
export const STEPS = ['Reported', 'Accepted', 'Technician found', 'Work done', 'Finished'] as const

export interface Progress {
  /** From 1. The last step that was reached. */
  step: number
  /** How full the pipe is, in percent. Between two steps when something is going on there. */
  filled: number
}

/** For example "Step 3 of 5: Technician found". */
export const stepText = ({ step }: Progress) =>
  `Step ${step} of ${STEPS.length}: ${STEPS[step - 1]}`

const at = (step: number, filled: number): Progress => ({ step, filled })

/** Null: the way ended before its end, so there is nothing to fill. */
export const PROGRESS: Record<Schemas['ComplaintStatus'], Progress | null> = {
  pending_admin_review: at(1, 12),
  awaiting_customer_info: at(1, 12),
  approved: at(2, 30),
  investigation_in_progress: at(2, 34),
  pending_assignment_approval: at(2, 40),
  assigned: at(3, 52),
  in_progress: at(3, 64),
  // The report is there, but nobody has accepted it yet.
  awaiting_completion_details: at(3, 74),
  pending_report_review: at(3, 78),
  awaiting_customer_confirmation: at(4, 88),
  completed: at(5, 100),
  rejected: null,
  cancelled: null,
}
