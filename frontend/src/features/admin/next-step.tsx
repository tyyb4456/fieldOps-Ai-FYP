import { LoaderCircle } from 'lucide-react'
import { Link } from 'react-router'
import { Attention } from '@/components/attention'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import type { Complaint } from '@/features/complaints/queries'
import { reviewPath } from './paths'
import { runsInBackground } from './queries'
import { CLOSED_BY, REVIEWS, STATUS } from './words'

/** Where the complaint is, and what happens next: a decision, the background, or other people. */
export function NextStep({ complaint }: { complaint: Complaint }) {
  const { status, pending_reviews, closed_by } = complaint
  if (pending_reviews.length > 0) {
    return (
      <Attention title="Needs your decision">
        <div className="flex w-full flex-col gap-2 sm:w-auto sm:flex-row sm:flex-wrap">
          {pending_reviews.map(({ review_id, type }) => (
            <Button key={review_id} asChild>
              <Link to={reviewPath(review_id)}>{REVIEWS[type].title}</Link>
            </Button>
          ))}
        </div>
      </Attention>
    )
  }
  const background = runsInBackground(complaint)
  return (
    <div role="status" className="flex flex-col items-start gap-2 rounded-2xl border bg-card p-4">
      {background ? (
        <>
          <p className="flex items-center gap-2 font-medium">
            <LoaderCircle aria-hidden className="size-4 animate-spin motion-reduce:animate-none" />
            The next step runs in the background
          </p>
          <p>This usually takes a few seconds. The page refreshes by itself.</p>
        </>
      ) : (
        <>
          <StatusBadge {...STATUS[status]} />
          <p>{status === 'completed' && closed_by ? CLOSED_BY[closed_by] : STATUS[status].text}</p>
        </>
      )}
    </div>
  )
}
