/** The same statuses as a technician reads them. */

import type { StatusWords } from '@/components/status-badge'
import type { Schemas } from '@/lib/api/client'

/** Amber is only for what waits for the technician. */
export const JOB_STATUS: Record<Schemas['WorkOrderStatus'], StatusWords> = {
  created: { label: 'No technician yet', tone: 'neutral' },
  assigned: { label: 'New', tone: 'attention' },
  in_progress: { label: 'In progress', tone: 'neutral' },
  awaiting_completion_details: { label: 'Report incomplete', tone: 'attention' },
  pending_report_review: { label: 'Report sent', tone: 'neutral' },
  completed: { label: 'Finished', tone: 'success' },
  cancelled: { label: 'Cancelled', tone: 'ended' },
}

/** What our team asks a technician. Questions to a customer are not here. */
export const QUESTIONS: Partial<Record<Schemas['InformationRequestKind'], string>> = {
  completion_details: 'Something is missing in your report',
  report_correction: 'Your report came back',
}
