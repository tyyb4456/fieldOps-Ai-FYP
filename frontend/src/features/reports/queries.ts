import { useQuery } from '@tanstack/react-query'
import { useApi } from '@/lib/api/api-context'
import { send, type Schemas } from '@/lib/api/client'
import type { ApiError } from '@/lib/api/errors'

export type CompletionReport = Schemas['CompletionReportOut']

/** What was done, the newest first. An admin also gets one that the customer does not see yet. */
export function useCompletionReports(complaintId: string) {
  const api = useApi()
  return useQuery<CompletionReport[], ApiError>({
    queryKey: ['reports', complaintId],
    queryFn: async ({ signal }) => {
      const { items } = await send(
        api.GET('/api/v1/complaints/{complaint_id}/reports', {
          params: { path: { complaint_id: complaintId } },
          signal,
        }),
      )
      return items
    },
  })
}
