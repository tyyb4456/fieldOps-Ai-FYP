import { useQuery } from '@tanstack/react-query'
import { useApi } from '@/lib/api/api-context'
import { send, type Schemas } from '@/lib/api/client'
import type { ApiError } from '@/lib/api/errors'

export type WorkOrder = Schemas['WorkOrderOut']

/** With `refetchInterval`, it is loaded again by itself. */
export function useWorkOrder(id: string, options: { refetchInterval?: number } = {}) {
  const api = useApi()
  return useQuery<WorkOrder, ApiError>({
    queryKey: ['work-order', id],
    ...options,
    queryFn: ({ signal }) =>
      send(
        api.GET('/api/v1/work-orders/{work_order_id}', {
          params: { path: { work_order_id: id } },
          signal,
        }),
      ),
  })
}
