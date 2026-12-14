import { useParams } from 'react-router'
import { Page } from '@/components/layout/page'
import { QueryState } from '@/components/states'
import { useReview } from '@/features/admin/queries'
import { ReviewDetail } from '@/features/admin/review-detail'
import { REVIEWS } from '@/features/admin/words'

export function AdminReview() {
  const { reviewId = '' } = useParams()
  const query = useReview(reviewId)
  const { data } = query
  return (
    <Page
      title={data ? `${REVIEWS[data.type].title} · ${data.complaint.display_reference}` : 'Review'}
    >
      <QueryState query={query}>
        {(review) => (
          // Nothing of another review stays open.
          <ReviewDetail
            key={review.review_id}
            review={review}
            onCheckAgain={() => void query.refetch()}
            isChecking={query.isFetching}
          />
        )}
      </QueryState>
    </Page>
  )
}
