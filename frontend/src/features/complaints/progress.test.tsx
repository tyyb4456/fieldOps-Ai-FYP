import { render, screen } from '@testing-library/react'
import type { Schemas } from '@/lib/api/client'
import { PROGRESS, STEPS } from './progress'
import { ProgressPipe } from './progress-pipe'

/** In the order in which a repair goes through them. */
const WAY: Schemas['ComplaintStatus'][] = [
  'pending_admin_review',
  'approved',
  'investigation_in_progress',
  'pending_assignment_approval',
  'assigned',
  'in_progress',
  'awaiting_completion_details',
  'pending_report_review',
  'awaiting_customer_confirmation',
  'completed',
]

it('never goes back on its way, and is full only at the end', () => {
  const filled = WAY.map((status) => PROGRESS[status]!.filled)
  expect(filled).toEqual([...new Set(filled)].sort((a, b) => a - b))
  expect(filled.filter((part) => part === 100)).toHaveLength(1)
  expect(PROGRESS.completed).toEqual({ step: STEPS.length, filled: 100 })
})

it('says the step in words', () => {
  render(<ProgressPipe status="in_progress" />)
  expect(screen.getByRole('img', { name: 'Step 3 of 5: Technician found' })).toBeInTheDocument()
})

it.each(['rejected', 'cancelled'] as const)('shows no pipe for %s', (status) => {
  render(<ProgressPipe status={status} />)
  expect(screen.queryByRole('img')).not.toBeInTheDocument()
})
