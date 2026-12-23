import type { Question } from '@/features/questions/use-answer'
import type { WorkOrder } from '@/features/work-orders/queries'
import { QUESTIONS } from './words'

/** Which dialog is open on a job, and for which question. */
export type JobDialog =
  | { kind: 'update' }
  | { kind: 'part' }
  | { kind: 'blocker' }
  | { kind: 'files' }
  | { kind: 'report'; question?: Question }
  | { kind: 'answer'; question: Question }

/** Someone can have other roles too. Here they only answer as the technician. */
export const questionsOf = (job: WorkOrder) =>
  job.information_requests.filter(
    ({ kind, allowed_actions }) => kind in QUESTIONS && allowed_actions.includes('answer'),
  )
