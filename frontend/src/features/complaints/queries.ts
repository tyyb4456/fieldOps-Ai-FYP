import { useQuery } from '@tanstack/react-query'
import { useApi } from '@/lib/api/api-context'
import { send, type Schemas } from '@/lib/api/client'
import type { ApiError } from '@/lib/api/errors'
import type { paths } from '@/lib/api/schema'
import { usePages } from '@/lib/query/use-pages'

export type Complaint = Schemas['ComplaintDetailsOut']
export type ListedComplaint = Schemas['ListedComplaintOut']
export type ComplaintAction = Schemas['ComplaintAction']

type ListQuery = NonNullable<paths['/api/v1/complaints']['get']['parameters']['query']>
export type ComplaintFilter = Omit<ListQuery, 'cursor'>

/** Without `id`, nothing is loaded. */
export function useComplaint(id: string | null) {
  const api = useApi()
  return useQuery<Complaint, ApiError>({
    queryKey: ['complaint', id],
    enabled: id !== null,
    queryFn: ({ signal }) =>
      send(
        api.GET('/api/v1/complaints/{complaint_id}', {
          params: { path: { complaint_id: id! } },
          signal,
        }),
      ),
  })
}

export function useComplaints(filter: ComplaintFilter) {
  const api = useApi()
  return usePages<ListedComplaint>(['complaints', filter], (cursor, signal) =>
    send(api.GET('/api/v1/complaints', { params: { query: { ...filter, cursor } }, signal })),
  )
}

/** Oldest first. */
export function useTimeline(id: string) {
  const api = useApi()
  return usePages<Schemas['TimelineItem']>(['timeline', id], (cursor, signal) =>
    send(
      api.GET('/api/v1/complaints/{complaint_id}/timeline', {
        params: { path: { complaint_id: id }, query: { cursor } },
        signal,
      }),
    ),
  )
}
