import type { PendingReview, Review } from '@/features/admin/queries'
import type { WorkOrder } from '@/features/work-orders/queries'
import type { Schemas } from '@/lib/api/client'
import { complaint, ID, noFiles, openAs } from './customer'
import { answerGet, page } from './server'

/** Made-up records as an admin gets them. */

export const REVIEW_ID = 'r0000000-0000-4000-8000-000000000001'
export const JOB_ID = 'w0000000-0000-4000-8000-000000000001'
const AT = '2026-12-01T09:00:00Z'

export const openAsAdmin = (path: string) => openAs(path, { roles: ['admin'], accounts: [] })

export const pending = (change: Partial<PendingReview> = {}): PendingReview => ({
  review_id: REVIEW_ID,
  type: 'complaint_review',
  kind: 'initial',
  version: 1,
  requested_at: AT,
  reason: null,
  complaint_id: ID,
  complaint_reference: 'FO-7',
  complaint_status: 'pending_admin_review',
  severity: 'not_working',
  priority: 'normal',
  description: 'Water is leaking.',
  account_name: 'Green Hotel',
  ...change,
})

export const review = (change: Partial<Review> = {}): Review => ({
  review_id: REVIEW_ID,
  type: 'complaint_review',
  kind: 'initial',
  version: 5,
  status: 'pending',
  requested_at: AT,
  reason: null,
  closed_reason: null,
  decision: null,
  allowed_actions: ['approve', 'reject', 'request_changes'],
  complaint: complaint({ priority: 'normal' }),
  customer_answers: [],
  work_order_id: null,
  technicians: null,
  investigation: null,
  attempt: null,
  manual_selection: false,
  report: null,
  work_updates: [],
  shareable_files: [],
  earlier_work: [],
  ...change,
})

type Technician = Schemas['TechnicianAssessment']

export const technician = (change: Partial<Technician> = {}): Technician => ({
  technician_id: 'tech-1',
  name: 'Amir Raza',
  rank: 1,
  rank_reasons: [{ code: 'expert_skills', count: 1 }],
  reasons: [],
  missing_skills: [],
  expired_skills: [],
  matched_skills: [{ code: 'PUMPS', proficiency: 'expert', valid_until: '2027-03-01' }],
  preferred_skills: [],
  region_matches: true,
  open_jobs: 1,
  max_active_jobs: 3,
  next_available_start: null,
  warnings: [],
  ...change,
})

export const investigation = (
  change: Partial<Schemas['InvestigationOut']> = {},
): Schemas['InvestigationOut'] => ({
  investigation_id: 'i1',
  status: 'plain',
  reason: null,
  summary: 'Asset: Pump, Aqua P-20. Required skills: PUMPS. Automatic investigation is off.',
  hypotheses: [],
  recommended_checks: [],
  safety_cautions: [],
  confidence: null,
  searches: 0,
  created_at: AT,
  ...change,
})

export const report = (change: Partial<Schemas['ReportOut']> = {}): Schemas['ReportOut'] => ({
  submission_id: 's1',
  version: 1,
  outcome: 'fixed',
  outcome_explanation: null,
  work_performed: ['Changed the seal.'],
  observations: [],
  parts_used: ['Seal 12 mm'],
  technician_notes: null,
  validation_result: 'complete',
  missing_fields: [],
  submitted_by: 'Amir Raza',
  submitted_at: AT,
  ...change,
})

export const assigned = (change: Partial<Schemas['AssignmentOut']> = {}) => ({
  assignment_id: 'as-1',
  technician_id: 'tech-1',
  technician_name: 'Amir Raza',
  status: 'active' as const,
  assigned_at: AT,
  started_at: AT,
  completed_at: null,
  ...change,
})

export const workOrder = (change: Partial<WorkOrder> = {}): WorkOrder => ({
  work_order_id: JOB_ID,
  display_reference: 'WO-3',
  status: 'in_progress',
  version: 8,
  instructions: null,
  scheduled_start: null,
  scheduled_end: null,
  started_at: AT,
  completed_at: null,
  created_at: AT,
  complaint: complaint({ priority: 'normal' }),
  allowed_actions: ['release'],
  required_skills: [
    { skill_id: 'k2', code: 'HVAC', requirement: 'preferred' },
    { skill_id: 'k1', code: 'PUMPS', requirement: 'required' },
  ],
  assignment: assigned(),
  assignment_history: [assigned()],
  updates: [],
  blocker: null,
  earlier_blockers: [],
  reports: [],
  report_start: null,
  information_requests: [],
  investigation: null,
  ...change,
})

export const blocker = (change: Partial<Schemas['BlockerOut']> = {}): Schemas['BlockerOut'] => ({
  blocker_id: 'b1',
  reason: 'part_missing',
  description: 'The new seal is not here.',
  reported_by: 'Amir Raza',
  reported_at: AT,
  ended_at: null,
  ended_how: null,
  ended_by: null,
  ...change,
})

export const summary = (
  change: Partial<Schemas['OperationsSummaryOut']> = {},
): Schemas['OperationsSummaryOut'] => ({
  pending_reviews: {
    complaint_review: 2,
    assignment_review: 0,
    report_review: 1,
    cancellation_request: 0,
  },
  complaints: { pending_admin_review: 2, pending_report_review: 1, in_progress: 0, completed: 4 },
  open_complaints: 3,
  open_safety_risks: 1,
  ...change,
})

export function emptyAdmin() {
  // The overview opens the first one that waits. Before the list, which has the same shape.
  answerGet('/reviews/:id', () => Response.json(review()))
  for (const path of [
    '/complaints',
    '/reviews/pending',
    '/complaints/:id/timeline',
    '/admin/complaints/:id/possible-originals',
  ]) {
    answerGet(path, () => page([]))
  }
  answerGet('/admin/operations/summary', () =>
    Response.json(
      summary({ pending_reviews: {}, complaints: {}, open_complaints: 0, open_safety_risks: 0 }),
    ),
  )
  answerGet('/work-orders/:id', () => Response.json(workOrder()))
  noFiles()
}
