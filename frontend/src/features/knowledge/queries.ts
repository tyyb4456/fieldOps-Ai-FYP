import { skipToken, useQuery } from '@tanstack/react-query'
import { useApi } from '@/lib/api/api-context'
import { send, type Schemas } from '@/lib/api/client'
import type { ApiError } from '@/lib/api/errors'

export type Found = Schemas['KnowledgeSearchOut']
export type FoundPart = Schemas['KnowledgeResultOut']

export function useKnowledgeSearch(question: string) {
  const api = useApi()
  return useQuery<Found, ApiError>({
    queryKey: ['knowledge', 'search', question],
    queryFn: question
      ? ({ signal }) =>
          send(
            api.POST('/api/v1/knowledge/search', { body: { query: question, limit: 5 }, signal }),
          )
      : skipToken,
  })
}

interface OfVersion {
  documentId: string
  versionId: string
}

/** The PDF itself, loaded with the sign-in. */
export function useOriginal({ documentId, versionId }: OfVersion) {
  const api = useApi()
  return useQuery<Blob, ApiError>({
    queryKey: ['knowledge', 'original', documentId, versionId],
    staleTime: Infinity,
    // It can have 50 MB, and it can be withdrawn.
    gcTime: 0,
    queryFn: async ({ signal }) => {
      const content = (await send(
        api.GET('/api/v1/knowledge/documents/{document_id}/versions/{version_id}/file', {
          params: { path: { document_id: documentId, version_id: versionId } },
          parseAs: 'blob',
          signal,
        }),
      )) as Blob
      // The browser may show it as a PDF, and never as a page of this app.
      return new Blob([content], { type: 'application/pdf' })
    },
  })
}
