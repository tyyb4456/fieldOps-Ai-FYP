import { CircleCheck } from 'lucide-react'
import { LoadMore } from '@/components/load-more'
import { Page } from '@/components/layout/page'
import { Section } from '@/components/section'
import { SegmentedFilter } from '@/components/segmented-filter'
import { EmptyState, QueryState } from '@/components/states'
import { useOpenQuestions } from '@/features/questions/queries'
import { Waiting, WaitingCard } from '@/features/questions/waiting'
import { JobCards } from '@/features/technician/job-cards'
import { nextJob } from '@/features/technician/next-job'
import { jobPath } from '@/features/technician/paths'
import { useJobs, type Job } from '@/features/technician/queries'
import { QUESTIONS } from '@/features/technician/words'
import { useFilters } from '@/lib/use-filters'

const STATES = [
  ['active', 'Open'],
  ['finished', 'Finished'],
] as const

export function Jobs() {
  const [parameters, filter] = useFilters()
  const state = parameters.get('state') === 'finished' ? 'finished' : 'active'
  const questions = useOpenQuestions('technician')
  const jobs = useJobs(state)
  // Also while the finished ones are shown.
  const open = useJobs('active')
  const isNew = ({ allowed_actions }: Job) => allowed_actions.includes('start')
  // It is big in the list below, and can be started there.
  const shown = state === 'active' ? nextJob(open.data ?? []) : undefined
  const newJobs = open.data?.filter((job) => isNew(job) && job !== shown) ?? []
  return (
    <Page title="My jobs">
      <div className="flex flex-col gap-10">
        <Waiting
          query={questions}
          empty={shown && isNew(shown) ? 'Only your next job, below.' : undefined}
          first={newJobs.map(({ work_order_id, display_reference, complaint }) => (
            <WaitingCard
              key={work_order_id}
              to={jobPath(work_order_id)}
              title={`New job · ${display_reference}`}
            >
              {complaint.description}
            </WaitingCard>
          ))}
        >
          {({ id, kind, work_order_id, complaint_reference, prompt }) => (
            <WaitingCard
              key={id}
              // A question to a technician always belongs to a job.
              to={jobPath(work_order_id!)}
              title={`${QUESTIONS[kind] ?? 'We have a question'} · ${complaint_reference}`}
            >
              {prompt}
            </WaitingCard>
          )}
        </Waiting>
        <Section title="Jobs">
          <div className="mb-4">
            <SegmentedFilter
              label="Which jobs"
              value={state}
              options={STATES}
              onChange={(value) => filter({ state: value === 'active' ? '' : value })}
            />
          </div>
          <QueryState
            query={jobs}
            isEmpty={(items) => items.length === 0}
            empty={
              state === 'active' ? (
                <EmptyState title="You have no open jobs" icon={CircleCheck}>
                  New jobs appear here by themselves as soon as our team gives you one.
                </EmptyState>
              ) : (
                <EmptyState title="You have no finished jobs" />
              )
            }
          >
            {(items) => (
              <>
                <JobCards jobs={items} />
                <LoadMore query={jobs} />
              </>
            )}
          </QueryState>
        </Section>
      </div>
    </Page>
  )
}
