import { useEffect, useRef } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useComplaint, type Complaint, type ListedComplaint } from '@/features/complaints/queries'
import { useApi } from '@/lib/api/api-context'
import { send, type Schemas } from '@/lib/api/client'
import type { ApiError } from '@/lib/api/errors'
import { BACKGROUND_INTERVAL, QUEUE_INTERVAL } from '@/lib/query/intervals'
import { useAction } from '@/lib/query/use-action'
import { usePages } from '@/lib/query/use-pages'

export type Review = Schemas['ReviewDetailsOut']
export type PendingReview = Schemas['PendingReviewItem']

export function useSummary() {
  const api = useApi()
  return useQuery<Schemas['OperationsSummaryOut'], ApiError>({
    queryKey: ['summary'],
    refetchInterval: QUEUE_INTERVAL,
    queryFn: ({ signal }) => send(api.GET('/api/v1/admin/operations/summary', { signal })),
  })
}

export function usePendingReviews(type?: Schemas['ReviewTypeFilter'], limit?: number) {
  const api = useApi()
  return usePages<PendingReview>(
    ['reviews', type, limit],
    (cursor, signal) =>
      send(
        api.GET('/api/v1/reviews/pending', { params: { query: { type, limit, cursor } }, signal }),
      ),
    { refetchInterval: QUEUE_INTERVAL },
  )
}

export function useReview(id: string) {
  const api = useApi()
  return useQuery<Review, ApiError>({
    queryKey: ['review', id],
    queryFn: ({ signal }) =>
      send(api.GET('/api/v1/reviews/{review_id}', { params: { path: { review_id: id } }, signal })),
  })
}

/** Nobody has to do anything now: the workflow takes the next step in some seconds. */
export const runsInBackground = ({ status, pending_reviews }: Complaint) =>
  status === 'approved' ||
  status === 'investigation_in_progress' ||
  (status === 'pending_report_review' &&
    !pending_reviews.some(({ type }) => type === 'report_review'))

/** A complaint that refreshes by itself while the next step runs in the background. */
export function useFollowedComplaint(id: string) {
  const queries = useQueryClient()
  const query = useComplaint(id, (complaint) =>
    runsInBackground(complaint) ? BACKGROUND_INTERVAL : false,
  )
  const version = query.data?.version
  const seen = useRef(version)
  useEffect(() => {
    if (seen.current !== undefined && seen.current !== version) {
      // What the page shows around it belongs to the same step.
      for (const name of ['timeline', 'work-order', 'review', 'reviews', 'summary']) {
        void queries.invalidateQueries({ queryKey: [name] })
      }
    }
    seen.current = version
  }, [queries, version])
  return query
}

/** What this one can be a duplicate of. */
export function usePossibleOriginals(complaintId: string, text: string) {
  const api = useApi()
  return usePages<ListedComplaint>(['possible-originals', complaintId, text], (cursor, signal) =>
    send(
      api.GET('/api/v1/admin/complaints/{complaint_id}/possible-originals', {
        params: {
          path: { complaint_id: complaintId },
          query: { q: text || undefined, cursor },
        },
        signal,
      }),
    ),
  )
}

const header = (key: string) => ({ 'Idempotency-Key': key })

export function useDecide(reviewId: string) {
  const api = useApi()
  return useAction((body: Schemas['DecisionBody'], key) =>
    send(
      api.POST('/api/v1/reviews/{review_id}/decision', {
        params: { path: { review_id: reviewId }, header: header(key) },
        body,
      }),
    ),
  )
}

export function useDecideAssignment(reviewId: string) {
  const api = useApi()
  return useAction((body: Schemas['AssignmentDecisionBody'], key) =>
    send(
      api.POST('/api/v1/reviews/{review_id}/assignment-decision', {
        params: { path: { review_id: reviewId }, header: header(key) },
        body,
      }),
    ),
  )
}

export function useUpdateComplaint(complaintId: string) {
  const api = useApi()
  return useAction((body: Schemas['ComplaintUpdate'], key) =>
    send(
      api.PATCH('/api/v1/admin/complaints/{complaint_id}', {
        params: { path: { complaint_id: complaintId } },
        // Sent with every change. Here the version already makes a repetition safe.
        headers: header(key),
        body,
      }),
    ),
  )
}

export function useCancelAsAdmin(complaintId: string) {
  const api = useApi()
  return useAction((body: Schemas['AdminCancelBody'], key) =>
    send(
      api.POST('/api/v1/admin/complaints/{complaint_id}/cancel', {
        params: { path: { complaint_id: complaintId }, header: header(key) },
        body,
      }),
    ),
  )
}

export function useRelease(workOrderId: string) {
  const api = useApi()
  return useAction((body: Schemas['ReleaseBody'], key) =>
    send(
      api.POST('/api/v1/work-orders/{work_order_id}/release', {
        params: { path: { work_order_id: workOrderId }, header: header(key) },
        body,
      }),
    ),
  )
}

/** The answer is the new list, with the new version of the job. */
export function useSetRequiredSkills(workOrderId: string) {
  const api = useApi()
  return useAction((body: Schemas['RequiredSkillsBody'], key) =>
    send(
      api.PUT('/api/v1/work-orders/{work_order_id}/required-skills', {
        params: { path: { work_order_id: workOrderId } },
        headers: header(key),
        body,
      }),
    ),
  )
}

export function useWithdrawQuestion(questionId: string) {
  const api = useApi()
  return useAction((body: Schemas['RequestCancellation'], key) =>
    send(
      api.POST('/api/v1/information-requests/{request_id}/cancel', {
        params: { path: { request_id: questionId }, header: header(key) },
        body,
      }),
    ),
  )
}
