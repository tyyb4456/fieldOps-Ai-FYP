import { useState } from 'react'
import { ArrowRight } from 'lucide-react'
import { Link } from 'react-router'
import { DateTime } from '@/components/date-time'
import { reviewPath } from '@/features/admin/paths'
import { REVIEWS } from '@/features/admin/words'
import type { Schemas } from '@/lib/api/client'

type Pinned = Schemas['PinnedCardOut']

const titleOf = ({ review_type, review_kind }: Pinned) =>
  review_kind === 'reopen' ? 'Check it again' : REVIEWS[review_type].title

/**
 * What waits for an admin in the complaint of this chat. They decide on the page of the review,
 * where they see everything that belongs to it.
 */
export function PinnedCards({ cards }: { cards: Pinned[] }) {
  const [first] = useState(cards)
  const news = cards.filter(({ entity }) => !first.some((one) => one.entity.id === entity.id))
  return (
    <>
      {cards.length > 0 && (
        <section
          aria-label="Waits for your decision"
          className="border-b bg-attention px-4 py-2 text-attention-foreground"
        >
          <div className="mx-auto max-w-3xl">
            <p className="text-sm">Waits for your decision</p>
            <ul>
              {cards.map((card) => (
                <li key={card.entity.id}>
                  <Link
                    to={reviewPath(card.entity.id)}
                    className="flex min-h-11 flex-wrap items-center gap-x-2 rounded-sm outline-none focus-visible:ring-3 focus-visible:ring-ring/50 md:min-h-9"
                  >
                    <span className="inline-flex items-center gap-1 font-medium underline">
                      {titleOf(card)}
                      <ArrowRight aria-hidden className="size-4" />
                    </span>
                    <span className="text-sm">
                      since <DateTime at={card.requested_at} />
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        </section>
      )}
      <p role="status" aria-label="New decisions in this chat" className="sr-only">
        {news.length > 0 && `Waits for your decision: ${news.map(titleOf).join(', ')}`}
      </p>
    </>
  )
}
