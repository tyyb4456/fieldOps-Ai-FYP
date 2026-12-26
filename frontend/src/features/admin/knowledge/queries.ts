import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useApi } from '@/lib/api/api-context'
import { send, type Schemas } from '@/lib/api/client'
import type { ApiError } from '@/lib/api/errors'
import { readNow, sendWithProgress } from '@/lib/api/upload'
import { BACKGROUND_INTERVAL } from '@/lib/query/intervals'
import { useAction } from '@/lib/query/use-action'
import { usePages } from '@/lib/query/use-pages'
import type { operations } from '@/lib/api/schema'

export type Document = Schemas['DocumentOut']
export type DocumentVersion = Schemas['DocumentVersionOut']
export type DocumentChange = Schemas['DocumentUpdate']
export type VersionText = Schemas['VersionTextOut']

type Query = NonNullable<operations['list_documents']['parameters']['query']>
export type DocumentFilter = Pick<Query, 'q' | 'status' | 'doc_type' | 'audience'>

type Form<Name extends 'register_document' | 'add_document_version'> =
  operations[Name]['requestBody']['content']['multipart/form-data']
export type NewDocument = Form<'register_document'>['details']
export type NewVersion = Form<'add_document_version'>['details']

const header = (idempotencyKey: string) => ({ 'Idempotency-Key': idempotencyKey })

/** A worker has something to do, so the screen looks again by itself. */
export const isInWork = ({ operation }: DocumentVersion) =>
  operation.status === 'queued' || operation.status === 'processing'

const isWorking = ({ versions }: Document) => versions.some(isInWork)

export function useDocuments(filter: DocumentFilter) {
  const api = useApi()
  return usePages<Document>(
    ['knowledge', 'list', filter],
    (cursor, signal) =>
      send(
        api.GET('/api/v1/knowledge/documents', {
          params: { query: { ...filter, cursor } },
          signal,
        }),
      ),
    { refreshAfter: (documents) => documents.some(isWorking) && BACKGROUND_INTERVAL },
  )
}

export function useDocument(id: string) {
  const api = useApi()
  return useQuery<Document, ApiError>({
    queryKey: ['knowledge', 'one', id],
    refetchInterval: ({ state }) =>
      Boolean(state.data && isWorking(state.data)) && BACKGROUND_INTERVAL,
    queryFn: ({ signal }) =>
      send(
        api.GET('/api/v1/knowledge/documents/{document_id}', {
          params: { path: { document_id: id } },
          signal,
        }),
      ),
  })
}

interface Upload<Details> {
  details: Details
  file: File
  /** Not part of what is compared: the same file keeps its key. */
  onProgress: (part: number) => void
}

async function formOf<Details>({ details, file, onProgress }: Upload<Details>) {
  const form = new FormData()
  form.set('details', JSON.stringify(details))
  form.set('file', await readNow(file))
  return {
    // The generated type of a file is text.
    body: { details, file: file.name },
    bodySerializer: () => form,
    fetch: sendWithProgress(form, onProgress),
  }
}

export function useAddDocument() {
  const api = useApi()
  return useAction(async (upload: Upload<NewDocument>, key) =>
    send(
      api.POST('/api/v1/knowledge/documents', {
        ...(await formOf(upload)),
        params: { header: header(key) },
      }),
    ),
  )
}

export function useAddVersion(documentId: string) {
  const api = useApi()
  return useAction(async (upload: Upload<NewVersion>, key) =>
    send(
      api.POST('/api/v1/knowledge/documents/{document_id}/versions', {
        ...(await formOf(upload)),
        params: { path: { document_id: documentId }, header: header(key) },
      }),
    ),
  )
}

interface OfVersion {
  documentId: string
  versionId: string
}

const pathOf = ({ documentId, versionId }: OfVersion) => ({
  document_id: documentId,
  version_id: versionId,
})

export function useCheckAgain(version: OfVersion) {
  const api = useApi()
  return useAction((_: void, key) =>
    send(
      api.POST('/api/v1/knowledge/documents/{document_id}/versions/{version_id}/check', {
        params: { path: pathOf(version), header: header(key) },
      }),
    ),
  )
}

export function usePrepare(version: OfVersion) {
  const api = useApi()
  return useAction((_: void, key) =>
    send(
      api.POST('/api/v1/knowledge/documents/{document_id}/versions/{version_id}/prepare', {
        params: { path: pathOf(version), header: header(key) },
      }),
    ),
  )
}

export function usePublish(version: OfVersion) {
  const api = useApi()
  return useAction((body: Schemas['PublishRequest'], key) =>
    send(
      api.POST('/api/v1/knowledge/documents/{document_id}/versions/{version_id}/publish', {
        params: { path: pathOf(version), header: header(key) },
        body,
      }),
    ),
  )
}

export function useRevoke(version: OfVersion) {
  const api = useApi()
  return useAction((body: Schemas['RevokeRequest'], key) =>
    send(
      api.POST('/api/v1/knowledge/documents/{document_id}/versions/{version_id}/revoke', {
        params: { path: pathOf(version), header: header(key) },
        body,
      }),
    ),
  )
}

export function useDeleteFile(version: OfVersion) {
  const api = useApi()
  return useAction<void, unknown>(() =>
    send(
      api.DELETE('/api/v1/knowledge/documents/{document_id}/versions/{version_id}/file', {
        params: { path: pathOf(version) },
      }),
    ),
  )
}

export function useChangeDocument(documentId: string) {
  const api = useApi()
  return useAction((body: DocumentChange) =>
    send(
      api.PATCH('/api/v1/knowledge/documents/{document_id}', {
        params: { path: { document_id: documentId } },
        body,
      }),
    ),
  )
}

/** One page as it was read. The one before stays until the next one is there. */
export function useVersionText(version: OfVersion, page: number) {
  const api = useApi()
  return useQuery<VersionText, ApiError>({
    queryKey: ['knowledge', 'text', version, page],
    placeholderData: keepPreviousData,
    queryFn: ({ signal }) =>
      send(
        api.GET('/api/v1/knowledge/documents/{document_id}/versions/{version_id}/text', {
          params: { path: pathOf(version), query: { page } },
          signal,
        }),
      ),
  })
}
