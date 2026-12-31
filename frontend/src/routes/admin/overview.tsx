import { CircleCheck } from 'lucide-react'
import { Link } from 'react-router'
import { IconSpot } from '@/components/icon-spot'
import { LoadingState, QueryState } from '@/components/states'
import { Page } from '@/components/layout/page'
import { Section } from '@/components/section'
import { Button } from '@/components/ui/button'
import { DecideNext } from '@/features/admin/decide-next'
import { usePendingReviews, useSummary } from '@/features/admin/queries'
import { REVIEW_TYPES, REVIEWS, STATUS } from '@/features/admin/words'
import { ProgressPipe } from '@/features/complaints/progress-pipe'
import type { Schemas } from '@/lib/api/client'
import { cn } from '@/lib/utils'

type Summary = Schemas['OperationsSummaryOut']
type Status = Schemas['ComplaintStatus']

const NEXT = 5
const FOCUS = 'outline-none focus-visible:ring-3 focus-visible:ring-ring/50'

export function Overview() {
  const summary = useSummary()
  const next = usePendingReviews(undefined, NEXT)
  return (
    <Page title="Overview">
      <div className="flex flex-col gap-10">
        <Section title="Needs your attention">
          <QueryState query={summary} loading={<LoadingState rows={1} />}>
            {(data) => <Waiting summary={data} />}
          </QueryState>
        </Section>
        <Section
          title="Decide next"
          action={
            <Button asChild variant="link" className="px-0 md:px-0">
              <Link to="/admin/reviews">See all reviews</Link>
            </Button>
          }
        >
          <QueryState
            query={next}
            isEmpty={(items) => items.length === 0}
            empty={
              <div className="flex items-center gap-4 rounded-3xl border bg-card p-5">
                <IconSpot icon={CircleCheck} />
                <p className="font-heading text-xl font-semibold">Nothing waits for a decision.</p>
              </div>
            }
          >
            {(items) => <DecideNext reviews={items} />}
          </QueryState>
        </Section>
        <Section title="Complaints">
          <QueryState query={summary}>{(data) => <Numbers summary={data} />}</QueryState>
        </Section>
      </div>
    </Page>
  )
}

/** Amber only where something waits. A type that this person does not decide is left out. */
function Waiting({ summary }: { summary: Summary }) {
  const types = REVIEW_TYPES.filter((type) => type in summary.pending_reviews)
  return (
    <ul className="grid grid-cols-2 gap-1.5 overflow-hidden rounded-3xl lg:auto-cols-fr lg:grid-flow-col lg:grid-cols-none">
      {types.map((type) => {
        const number = summary.pending_reviews[type] ?? 0
        const { waiting, filter } = REVIEWS[type]
        return (
          <li key={type}>
            <Link
              to={`/admin/reviews?type=${filter}`}
              className={cn(
                'flex h-full flex-col rounded-md border p-4 ring-inset hover:underline lg:p-5',
                number > 0
                  ? 'border-transparent bg-attention text-attention-foreground'
                  : 'bg-card text-muted-foreground',
                FOCUS,
              )}
            >
              <span className="font-heading text-4xl font-semibold tabular-nums">{number}</span>{' '}
              {waiting}
            </Link>
          </li>
        )
      })}
    </ul>
  )
}

function Numbers({ summary }: { summary: Summary }) {
  const used = (Object.keys(STATUS) as Status[]).filter((status) => summary.complaints[status])
  return (
    <div className="flex flex-col gap-4">
      <p>
        <strong>{summary.open_complaints}</strong> open,{' '}
        <strong>{summary.open_safety_risks}</strong> of them with a safety risk
      </p>
      {used.length > 0 && (
        <ul aria-label="Complaints by status" className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {used.map((status) => (
            <li key={status}>
              <Link
                to={`/admin/complaints?${new URLSearchParams({ state: 'all', status })}`}
                className={cn(
                  'flex min-h-11 items-center justify-between gap-3 rounded-2xl border bg-card px-4 py-3 transition-colors hover:border-primary/50',
                  FOCUS,
                )}
              >
                <span className="flex-1">{STATUS[status].label}</span>{' '}
                <ProgressPipe status={status} isDecoration className="w-20 shrink-0" />
                <span className="min-w-6 text-right font-heading text-xl font-semibold tabular-nums">
                  {summary.complaints[status]}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
