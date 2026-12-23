/** Jobs, reports and skills in words for the staff. */

import type { StatusWords } from '@/components/status-badge'
import type { Schemas } from '@/lib/api/client'

export const WORK_STATUS: Record<Schemas['WorkOrderStatus'], StatusWords> = {
  created: { label: 'No technician yet', tone: 'neutral' },
  assigned: { label: 'Not started', tone: 'neutral' },
  in_progress: { label: 'In progress', tone: 'neutral' },
  awaiting_completion_details: { label: 'Report incomplete', tone: 'neutral' },
  pending_report_review: { label: 'Report sent', tone: 'neutral' },
  completed: { label: 'Finished', tone: 'success' },
  cancelled: { label: 'Cancelled', tone: 'ended' },
}

export const OUTCOMES: Record<Schemas['CompletionOutcome'], StatusWords> = {
  fixed: { label: 'Fixed', tone: 'success' },
  not_fixed: { label: 'Not fixed', tone: 'danger' },
}

export const UPDATE_TYPES: Record<Schemas['WorkUpdateType'], string> = {
  observation: 'Seen',
  measurement: 'Measured',
  work_performed: 'Done',
  note: 'Note',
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

/** "ELECTRICAL" → "Electrical". Short ones such as "HVAC" are abbreviations. */
export function skillName(code: string) {
  const words = code.replaceAll('_', ' ')
  if (code.length <= 4) return words
  return words.charAt(0).toUpperCase() + words.slice(1).toLowerCase()
}
