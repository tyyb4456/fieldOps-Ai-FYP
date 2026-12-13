import { useQuery } from '@tanstack/react-query'
import { useApi } from '@/lib/api/api-context'
import { send, type Schemas } from '@/lib/api/client'
import type { Question } from '@/features/questions/use-answer'
import type { ApiError } from '@/lib/api/errors'
import { useAction } from '@/lib/query/use-action'
import { usePages } from '@/lib/query/use-pages'

export type OwnAsset = Schemas['OwnAssetOut']
export type Similar = Schemas['SimilarComplaintOut']

export function useOwnAssets(text: string) {
  const api = useApi()
  return usePages<OwnAsset>(['own-assets', text], (cursor, signal) =>
    send(
      api.GET('/api/v1/me/assets', {
        params: { query: { q: text || undefined, cursor } },
        signal,
      }),
    ),
  )
}

/** What may be the same problem. Nothing is loaded without an asset. */
export function useSimilar(assetId: string | null) {
  const api = useApi()
  return useQuery<Similar[], ApiError>({
    queryKey: ['similar', assetId],
    enabled: assetId !== null,
    queryFn: async ({ signal }) => {
      const query = { asset_id: assetId }
      const { items } = await send(
        api.GET('/api/v1/complaints/similar', { params: { query }, signal }),
      )
      return items
    },
  })
}

/** What waits for this person as a customer, also when they have other roles. */
export function useOpenQuestions() {
  const api = useApi()
  return usePages<Question>(['questions', 'customer'], (cursor, signal) =>
    send(
      api.GET('/api/v1/information-requests', {
        params: { query: { status: 'open', addressee: 'customer', cursor } },
        signal,
      }),
    ),
  )
}

const header = (key: string) => ({ 'Idempotency-Key': key })

export function useReportProblem() {
  const api = useApi()
  return useAction((body: Schemas['ComplaintCreate'], key) =>
    send(api.POST('/api/v1/complaints', { params: { header: header(key) }, body })),
  )
}

interface OnComplaint<Body> {
  complaintId: string
  body: Body
}

const target = (complaint_id: string, key: string) => ({
  path: { complaint_id },
  header: header(key),
})

export function useAddNote() {
  const api = useApi()
  return useAction(({ complaintId, body }: OnComplaint<Schemas['NoteCreate']>, key) =>
    send(
      api.POST('/api/v1/complaints/{complaint_id}/notes', {
        params: target(complaintId, key),
        body,
      }),
    ),
  )
}

export function useCancelComplaint() {
  const api = useApi()
  return useAction(({ complaintId, body }: OnComplaint<Schemas['CancelBody']>, key) =>
    send(
      api.POST('/api/v1/complaints/{complaint_id}/cancel', {
        params: target(complaintId, key),
        body,
      }),
    ),
  )
}

export function useResolve() {
  const api = useApi()
  return useAction(({ complaintId, body }: OnComplaint<Schemas['ResolutionBody']>, key) =>
    send(
      api.POST('/api/v1/complaints/{complaint_id}/resolution', {
        params: target(complaintId, key),
        body,
      }),
    ),
  )
}

export function useReopen() {
  const api = useApi()
  return useAction(({ complaintId, body }: OnComplaint<Schemas['ReopenBody']>, key) =>
    send(
      api.POST('/api/v1/complaints/{complaint_id}/reopen', {
        params: target(complaintId, key),
        body,
      }),
    ),
  )
}
