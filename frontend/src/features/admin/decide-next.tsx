import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { DateTime } from '@/components/date-time'
import { Hero } from '@/components/hero'
import { Button } from '@/components/ui/button'
import { Alerts } from '@/features/complaints/severity'
import { EquipmentPicture } from '@/features/equipment/picture'
import type { Schemas } from '@/lib/api/client'
import { DecisionDialog } from './decision-dialog'
import { wordsFor } from './decisions'
import { reviewPath } from './paths'
import { useReview, type PendingReview } from './queries'
import { NO_CHOICES } from './report-choices'
import { ReviewList } from './review-list'
import { titleOf } from './words'

interface Open {
  reviewId: string
  decision: Schemas['Decision']
}

/** The first one is open, and the others follow. */
export function DecideNext({ reviews }: { reviews: PendingReview[] }) {
  const [first, ...others] = reviews
  // Not inside of the first one: the dialog and its text stay when somebody else was faster.
  const [open, setOpen] = useState<Open | null>(null)
  return (
    <div className="flex flex-col gap-4">
      {first && (
        <First
          review={first}
          onDecide={(decision) => setOpen({ reviewId: first.review_id, decision })}
        />
      )}
      {others.length > 0 && <ReviewList reviews={others} />}
      {open && <Decision key={open.reviewId} {...open} onClose={() => setOpen(null)} />}
    </div>
  )
}

function Decision({ reviewId, decision, onClose }: Open & { onClose: () => void }) {
  const { data } = useReview(reviewId)
  return (
    data && (
      <DecisionDialog review={data} decision={decision} choices={NO_CHOICES} onClose={onClose} />
    )
  )
}

interface FirstProps {
  review: PendingReview
  onDecide: (decision: Schemas['Decision']) => void
}

function First({ review, onDecide }: FirstProps) {
  const { review_id, type, description, account_name, requested_at } = review
  // For what the list does not say. Without it, the link still leads to everything.
  const { data } = useReview(review_id)
  const link = useFocusOnNext(review_id)
  // The others need a report or a list of people that has to be read first.
  const decisions = type === 'complaint_review' ? (data?.allowed_actions ?? []) : []
  return (
    <Hero picture={<EquipmentPicture type={data?.complaint.asset?.type_name} />}>
      <p>
        <Link
          ref={link}
          to={reviewPath(review_id)}
          className="rounded-sm underline underline-offset-4 outline-none focus-visible:ring-3 focus-visible:ring-ring"
        >
          {review.complaint_reference} · {titleOf(review)}
        </Link>
      </p>
      <p className="line-clamp-4 font-heading text-2xl leading-tight font-semibold wrap-anywhere">
        {description}
      </p>
      <div className="flex flex-wrap items-center gap-2 text-strong-foreground/85">
        <Alerts severity={review.severity} priority={review.priority} />
        <span className="wrap-anywhere">
          {account_name} · <DateTime at={requested_at} />
        </span>
      </div>
      {/* As high as the buttons, so that nothing jumps when they come. */}
      <div className="flex min-h-11 w-full flex-col gap-2 sm:flex-row sm:flex-wrap md:min-h-9">
        {type === 'complaint_review' ? (
          decisions.map((decision) => (
            <Button
              key={decision}
              variant={decision === 'approve' ? 'light' : 'light-outline'}
              onClick={() => onDecide(decision)}
            >
              {data && wordsFor(data, decision).button}
            </Button>
          ))
        ) : (
          <Button asChild variant="light">
            <Link to={reviewPath(review_id)}>Open it to decide</Link>
          </Button>
        )}
      </div>
    </Hero>
  )
}

/** After a decision its button is gone, and the keyboard goes on with the next one. */
function useFocusOnNext(id: string) {
  const link = useRef<HTMLAnchorElement>(null)
  const last = useRef(id)
  useEffect(() => {
    if (last.current === id) return
    last.current = id
    if (document.activeElement === document.body) link.current?.focus({ preventScroll: true })
  }, [id])
  return link
}
