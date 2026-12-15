import { useMutation, useQuery } from '@tanstack/react-query'
import { useApi } from '@/lib/api/api-context'
import { send, type Schemas } from '@/lib/api/client'
import { ApiError } from '@/lib/api/errors'
import { FILE_CONTENT, useAction } from '@/lib/query/use-action'

export type SavedFile = Schemas['FileOut']

/** Where a new file goes: a complaint of the customer, or the job of the technician. */
export type Target = { complaintId: string } | { workOrderId: string }

export function useComplaintFiles(complaintId: string) {
  const api = useApi()
  return useQuery<SavedFile[], ApiError>({
    queryKey: ['files', complaintId],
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

/** A file that was saved again after it was chosen cannot be read by the browser any more. */
async function readNow(file: File) {
  try {
    return new File([await file.arrayBuffer()], file.name, { type: file.type })
  } catch {
    throw new ApiError(
      422,
      'FILE_NOT_READABLE',
      'This file was changed or moved after you chose it. Choose it again.',
    )
  }
}

function headersOf(text: string) {
  const headers = new Headers()
  for (const line of text.trim().split(/[\r\n]+/)) {
    const at = line.indexOf(':')
    if (at > 0) headers.append(line.slice(0, at).trim(), line.slice(at + 1).trim())
  }
  return headers
}

/**
 * `fetch` cannot tell how much of a request has left, so the file goes with XMLHttpRequest.
 * The client has added the sign-in and the organization to `request` already.
 */
function sendWithProgress(form: FormData, onProgress: (part: number) => void) {
  return (request: Request) =>
    new Promise<Response>((resolve, reject) => {
      const xhr = new XMLHttpRequest()
      xhr.open(request.method, request.url)
      request.headers.forEach((value, name) => {
        // The browser writes its own, with the boundary of this form.
        if (name.toLowerCase() !== 'content-type') xhr.setRequestHeader(name, value)
      })
      xhr.responseType = 'arraybuffer'
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable) onProgress(event.loaded / event.total)
      }
      xhr.onload = () =>
        resolve(
          new Response(xhr.response as ArrayBuffer, {
            status: xhr.status,
            statusText: xhr.statusText,
            headers: headersOf(xhr.getAllResponseHeaders()),
          }),
        )
      // `send` turns this into "the server could not be reached".
      xhr.onerror = () => reject(new TypeError('The upload broke off.'))
      xhr.ontimeout = xhr.onerror
      xhr.onabort = () => reject(new DOMException('Stopped', 'AbortError'))
      xhr.send(form)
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
