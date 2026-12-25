import { ApiError } from './errors'

/** A file that was saved again after it was chosen cannot be read by the browser any more. */
export async function readNow(file: File) {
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
export function sendWithProgress(form: FormData, onProgress: (part: number) => void) {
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
