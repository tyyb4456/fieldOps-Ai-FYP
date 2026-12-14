import { useInfiniteQuery } from '@tanstack/react-query'
import { useApi } from '@/lib/api/api-context'
import { send, type Schemas } from '@/lib/api/client'
import type { ApiError } from '@/lib/api/errors'
import { useAction } from '@/lib/query/use-action'

export type TimeOffEntry = Schemas['TimeOffOut']
type Page = Schemas['TimeOffPage']

/** The ID of a technician, for an admin. Null: their own, for a technician. */
export type Whose = string | null

/** The entries of all pages loaded so far, and the technician's own clock. */
export function useTimeOff(whose: Whose) {
  const api = useApi()
  return useInfiniteQuery<
    Page,
    ApiError,
    { zone: string; entries: TimeOffEntry[] },
    (string | null)[],
    string | undefined
  >({
    queryKey: ['time-off', whose],
    queryFn: ({ pageParam: cursor, signal }) =>
      whose === null
        ? send(api.GET('/api/v1/technician/time-off', { params: { query: { cursor } }, signal }))
        : send(
            api.GET('/api/v1/admin/technicians/{technician_id}/time-off', {
              params: { path: { technician_id: whose }, query: { cursor } },
              signal,
            }),
          ),
    initialPageParam: undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    select: ({ pages }) => ({
      zone: pages[0]!.time_zone,
      entries: pages.flatMap(({ items }) => items),
    }),
  })
}

export function useAddTimeOff(whose: Whose) {
  const api = useApi()
  return useAction((body: Schemas['TimeOffCreate'], key) => {
    const header = { 'Idempotency-Key': key }
    return whose === null
      ? send(api.POST('/api/v1/technician/time-off', { params: { header }, body }))
      : send(
          api.POST('/api/v1/admin/technicians/{technician_id}/time-off', {
            params: { path: { technician_id: whose }, header },
            body,
          }),
        )
  })
}

/** Cancelling it again changes nothing, so it needs no key. */
export function useCancelTimeOff(whose: Whose) {
  const api = useApi()
  return useAction(async (time_off_id: string) => {
    if (whose === null) {
      await send(
        api.DELETE('/api/v1/technician/time-off/{time_off_id}', {
          params: { path: { time_off_id } },
        }),
      )
    } else {
      await send(
        api.DELETE('/api/v1/admin/technicians/{technician_id}/time-off/{time_off_id}', {
          params: { path: { technician_id: whose, time_off_id } },
        }),
      )
    }
  })
}
