import { CircleCheck } from 'lucide-react'
import { FilterSelect } from '@/components/filter-select'
import { LoadMore } from '@/components/load-more'
import { Page } from '@/components/layout/page'
import { EmptyState, QueryState } from '@/components/states'
import { usePendingReviews } from '@/features/admin/queries'
import { ReviewList } from '@/features/admin/review-list'
import { REVIEW_TYPES, REVIEWS } from '@/features/admin/words'
import { oneOf, useFilters } from '@/lib/use-filters'

const TYPES = REVIEW_TYPES.map((type) => REVIEWS[type].filter)
const OPTIONS = [
  ['', 'Everything'],
  ...REVIEW_TYPES.map((type) => [REVIEWS[type].filter, REVIEWS[type].waiting] as const),
] as const

export function Reviews() {
  const [parameters, filter] = useFilters()
  const type = oneOf(parameters.get('type'), TYPES)
  const query = usePendingReviews(type)
  return (
    <Page title="Reviews">
      <div className="mb-6 sm:max-w-xs">
        <FilterSelect
          label="Show"
          value={type ?? ''}
          options={OPTIONS}
          onChange={(next) => filter({ type: next })}
        />
      </div>
      <QueryState
        query={query}
        isEmpty={(items) => items.length === 0}
        empty={
          <EmptyState title="Nothing waits for a decision" icon={CircleCheck}>
            {type && 'There may be other reviews. Choose “Everything” to see them.'}
          </EmptyState>
        }
      >
        {(items) => (
          <>
            <ReviewList reviews={items} />
            <LoadMore query={query} />
          </>
        )}
      </QueryState>
    </Page>
  )
}
