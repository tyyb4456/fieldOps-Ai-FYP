import { DateTime } from '@/components/date-time'
import { RecordList, type Column } from '@/components/record-list'
import { StatusBadge } from '@/components/status-badge'
import { Badge } from '@/components/ui/badge'
import { SEVERITIES } from '@/features/complaints/words'
import type { Schemas } from '@/lib/api/client'
import { reviewPath } from './paths'
import type { PendingReview } from './queries'
import { PRIORITIES, REVIEWS } from './words'

const titleOf = ({ type, kind }: PendingReview) =>
  kind === 'reopen' ? 'Check it again' : REVIEWS[type].title

/** Only a safety risk stands out. */
export function Severity({ severity }: { severity: Schemas['Severity'] | null }) {
  if (!severity) return 'Not known'
  if (severity !== 'safety_risk') return SEVERITIES[severity]
  return <Badge variant="destructive">{SEVERITIES[severity]}</Badge>
}

const COLUMNS: Column<PendingReview>[] = [
  { title: 'Problem', cell: ({ description }) => <p className="line-clamp-2">{description}</p> },
  { title: 'Customer', cell: ({ account_name }) => account_name, className: 'min-w-44' },
  {
    title: 'How bad',
    cell: ({ severity }) => <Severity severity={severity} />,
    className: 'min-w-32',
  },
  { title: 'Priority', cell: ({ priority }) => <StatusBadge {...PRIORITIES[priority]} /> },
  {
    title: 'Waiting since',
    cell: ({ requested_at }) => <DateTime at={requested_at} />,
    className: 'whitespace-nowrap',
  },
]

export function ReviewList({ reviews }: { reviews: PendingReview[] }) {
  return (
    <RecordList
      label="Reviews"
      items={reviews}
      keyOf={({ review_id }) => review_id}
      link={(review) => ({
        to: reviewPath(review.review_id),
        text: `${review.complaint_reference} · ${titleOf(review)}`,
      })}
      linkTitle="Decision"
      columns={COLUMNS}
      card={(review) => (
        <>
          <p className="mt-1 line-clamp-2 wrap-anywhere">{review.description}</p>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
            {review.severity === 'safety_risk' && <Severity severity={review.severity} />}
            {review.priority !== 'normal' && (
              <Badge variant="outline">{PRIORITIES[review.priority].label} priority</Badge>
            )}
            <span className="wrap-anywhere">
              {review.account_name} · <DateTime at={review.requested_at} />
            </span>
          </div>
        </>
      )}
    />
  )
}
