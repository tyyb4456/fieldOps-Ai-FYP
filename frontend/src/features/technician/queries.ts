import { useApi } from '@/lib/api/api-context'
import { send, type Schemas } from '@/lib/api/client'
import { QUEUE_INTERVAL } from '@/lib/query/intervals'
import { useAction } from '@/lib/query/use-action'
import { usePages } from '@/lib/query/use-pages'

export type Job = Schemas['AssignedWorkOrder']

/** Their own jobs, newest first. Also for an admin, who could see all. */
export function useJobs(status: Schemas['AssignedFilter']) {
  const api = useApi()
  return usePages<Job>(
    ['jobs', status],
    (cursor, signal) =>
      send(
        api.GET('/api/v1/work-orders/assigned', { params: { query: { status, cursor } }, signal }),
      ),
    { refetchInterval: QUEUE_INTERVAL },
  )
}

const parameters = (workOrderId: string, key: string) => ({
  path: { work_order_id: workOrderId },
  header: { 'Idempotency-Key': key },
})

export function useStart(workOrderId: string) {
  const api = useApi()
  return useAction((body: Schemas['StartBody'], key) =>
    send(
      api.POST('/api/v1/work-orders/{work_order_id}/start', {
        params: parameters(workOrderId, key),
        body,
      }),
    ),
  )
}

export function useAddUpdate(workOrderId: string) {
  const api = useApi()
  return useAction((body: Schemas['ObservationBody'], key) =>
    send(
      api.POST('/api/v1/work-orders/{work_order_id}/observations', {
        params: parameters(workOrderId, key),
        body,
      }),
    ),
  )
}

export function useReportBlocker(workOrderId: string) {
  const api = useApi()
  return useAction((body: Schemas['BlockerBody'], key) =>
    send(
      api.POST('/api/v1/work-orders/{work_order_id}/blockers', {
        params: parameters(workOrderId, key),
        body,
      }),
    ),
  )
}

export function useEndBlocker(workOrderId: string) {
  const api = useApi()
  return useAction((blockerId: string, key) => {
    const { path, header } = parameters(workOrderId, key)
    return send(
      api.POST('/api/v1/work-orders/{work_order_id}/blockers/{blocker_id}/end', {
        params: { path: { ...path, blocker_id: blockerId }, header },
      }),
    )
  })
}

export function useSendReport(workOrderId: string) {
  const api = useApi()
  return useAction((body: Schemas['CompletionBody'], key) =>
    send(
      api.POST('/api/v1/work-orders/{work_order_id}/completion', {
        params: parameters(workOrderId, key),
        body,
      }),
    ),
  )
}
