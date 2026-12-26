import { useMutation, useQuery } from '@tanstack/react-query'
import { useApi } from '@/lib/api/api-context'
import { send, type Schemas } from '@/lib/api/client'
import type { ApiError } from '@/lib/api/errors'
import { readNow, sendWithProgress } from '@/lib/api/upload'
import { FILE_CONTENT, useAction } from '@/lib/query/use-action'

export type SavedFile = Schemas['FileOut']

/** Where a new file goes: a complaint of the customer, or the job of the technician. */
export type Target = { complaintId: string } | { workOrderId: string }

const SOON = 5_000
const LATER = 60_000

/** How long to wait before looking again whether a check is finished. Mostly it takes seconds,
 * but without a scanner a file can wait for days. */
export function nextLook(files: SavedFile[] | undefined, now = Date.now()) {
  const waiting = (files ?? []).filter(({ state }) => state === 'checking')
  if (waiting.length === 0) return false
  const newest = Math.max(...waiting.map(({ created_at }) => Date.parse(created_at)))
  return now - newest < 2 * 60_000 ? SOON : LATER
}

export function useComplaintFiles(complaintId: string) {
  const api = useApi()
  return useQuery<SavedFile[], ApiError>({
    queryKey: ['files', complaintId],
    refetchInterval: ({ state }) => nextLook(state.data),
    queryFn: async ({ signal }) => {
      const { items } = await send(
        api.GET('/api/v1/complaints/{complaint_id}/files', {
          params: { path: { complaint_id: complaintId } },
          signal,
        }),
      )
      return items
    },
  })
}

export interface Upload {
  target: Target
  file: File
  /** For a form that is sent later, which names it in `evidence_ids`. */
  draft: boolean
  /** Not part of what is compared: the same file keeps its key. */
  onProgress?: (part: number) => void
}

/** One file in one request. The same file keeps its key until an answer comes. */
export function useUploadFile() {
  const api = useApi()
  return useAction(async ({ target, file, draft, onProgress }: Upload, key) => {
    const form = new FormData()
    form.set('file', await readNow(file))
    form.set('draft', String(draft))
    const options = {
      params: { header: { 'Idempotency-Key': key } },
      // The generated type of a file is text.
      body: { file: file.name, draft },
      bodySerializer: () => form,
      fetch: sendWithProgress(form, onProgress ?? (() => undefined)),
    }
    return send(
      'complaintId' in target
        ? api.POST('/api/v1/complaints/{complaint_id}/files', {
            ...options,
            params: { ...options.params, path: { complaint_id: target.complaintId } },
          })
        : api.POST('/api/v1/work-orders/{work_order_id}/files', {
            ...options,
            params: { ...options.params, path: { work_order_id: target.workOrderId } },
          }),
    )
  })
}

/** The file or its preview, loaded with the sign-in. A plain link cannot carry it. */
export function useFileContent(id: string, { preview }: { preview: boolean }) {
  const api = useApi()
  return useQuery<Blob, ApiError>({
    queryKey: [FILE_CONTENT, id, preview],
    staleTime: Infinity,
    queryFn: ({ signal }) =>
      send(
        api.GET('/api/v1/files/{file_id}/content', {
          params: { path: { file_id: id }, query: { preview } },
          parseAs: 'blob',
          signal,
        }),
      ) as Promise<Blob>,
  })
}

const ENDINGS: Record<string, string> = {
  'image/jpeg': 'jpg',
  'image/png': 'png',
  'image/webp': 'webp',
  'application/pdf': 'pdf',
}

/** With the ending of what the file really is, as the server names it too. */
export function downloadName({ file_name, content_type }: SavedFile) {
  const stem = file_name.includes('.') ? file_name.slice(0, file_name.lastIndexOf('.')) : file_name
  return `${stem || 'file'}.${ENDINGS[content_type] ?? 'bin'}`
}

/** Saves the file on the device. A PDF is never shown inside our pages. */
export function useDownloadFile(file: SavedFile) {
  const api = useApi()
  return useMutation<void, ApiError, void>({
    mutationFn: async () => {
      const content = (await send(
        api.GET('/api/v1/files/{file_id}/content', {
          params: { path: { file_id: file.id } },
          parseAs: 'blob',
        }),
      )) as Blob
      const address = URL.createObjectURL(content)
      const link = document.createElement('a')
      link.href = address
      link.download = downloadName(file)
      link.click()
      // Some browsers read it a little later.
      setTimeout(() => URL.revokeObjectURL(address), 10_000)
    },
  })
}
