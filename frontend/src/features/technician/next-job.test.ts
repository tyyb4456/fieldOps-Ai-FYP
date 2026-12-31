import { listedJob } from '@/test/technician'
import { nextJob } from './next-job'

const job = (work_order_id: string, change: Parameters<typeof listedJob>[0]) =>
  listedJob({ work_order_id, blocker: null, scheduled_start: null, ...change })
const at = (day: number) => `2026-12-0${day}T09:00:00Z`

it.each([
  [
    'what was begun',
    [
      job('new', { status: 'assigned', created_at: at(1) }),
      job('begun', { status: 'in_progress', created_at: at(2) }),
    ],
    'begun',
  ],
  [
    'what is planned first',
    [
      job('later', { status: 'assigned', created_at: at(1), scheduled_start: at(8) }),
      job('sooner', { status: 'assigned', created_at: at(2), scheduled_start: at(5) }),
    ],
    'sooner',
  ],
  [
    'what has waited longest',
    [
      job('young', { status: 'assigned', created_at: at(3) }),
      job('old', { status: 'assigned', created_at: at(2) }),
    ],
    'old',
  ],
  ['nothing that is with the team', [job('sent', { status: 'pending_report_review' })], undefined],
  ['nothing without jobs', [], undefined],
] as const)('is %s', (_, jobs, id) => {
  expect(nextJob([...jobs])?.work_order_id).toBe(id)
})
