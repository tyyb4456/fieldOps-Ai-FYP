import type { Job } from './queries'

/** What a technician can work on now. Not while the report is with the team. */
const isOpen = ({ status, blocker }: Job) =>
  !blocker && ['assigned', 'in_progress', 'awaiting_completion_details'].includes(status)

/** A planned time counts, and without one the job that has waited longest. */
const when = ({ scheduled_start, created_at }: Job) => Date.parse(scheduled_start ?? created_at)

/** The one to show big: what was begun comes before what is new. */
export function nextJob(jobs: Job[]): Job | undefined {
  const begun = ({ status }: Job) => (status === 'assigned' ? 1 : 0)
  return jobs
    .filter(isOpen)
    .toSorted((a, b) => begun(a) - begun(b) || when(a) - when(b))
    .at(0)
}
