import { http, HttpResponse, type JsonBodyType } from 'msw'
import { setupServer } from 'msw/node'
import type { Schemas } from '@/lib/api/client'

/** The API in tests. A request that a test did not expect fails the test. */
export const url = (path: string) => `*/api/v1${path}`

/** Every screen has the bell, so its number has an answer from the start. */
export const server = setupServer(
  http.get(url('/notifications/unread'), () => HttpResponse.json({ unread: 0 })),
)

export function refusal(
  status: number,
  code: string,
  details: Schemas['ErrorDetails'] = {},
  message = 'From the server',
) {
  const body: Schemas['ErrorResponse'] = {
    error: { code, message, details, request_id: 'req-1' },
  }
  return HttpResponse.json(body as JsonBodyType, { status })
}

interface Sent {
  key: string | null
  body: Record<string, unknown>
}

type Answer = (sent: Sent) => Response | Promise<Response>

/** Answers every request of this kind, and keeps what was sent. */
function answerChange(method: 'post' | 'patch' | 'put', path: string, answer: Answer) {
  const sent: Sent[] = []
  server.use(
    http[method](url(path), async ({ request }) => {
      // Some changes need no body.
      const body = JSON.parse((await request.text()) || '{}') as Sent['body']
      const one = { key: request.headers.get('Idempotency-Key'), body }
      sent.push(one)
      return answer(one)
    }),
  )
  return sent
}

export const answerPost = (path: string, answer: Answer) => answerChange('post', path, answer)
export const answerPatch = (path: string, answer: Answer) => answerChange('patch', path, answer)
export const answerPut = (path: string, answer: Answer) => answerChange('put', path, answer)

/** Answers every DELETE of this path with "done", and counts them. */
export function answerDelete(path: string, answer = () => new Response(null, { status: 204 })) {
  const sent: string[] = []
  server.use(
    http.delete(url(path), ({ request }) => {
      sent.push(new URL(request.url).pathname)
      return answer()
    }),
  )
  return sent
}

/** A list with one page. */
export const page = (items: unknown[], next_cursor: string | null = null) =>
  Response.json({ items, next_cursor })

/** Answers every GET of this path, and keeps the requests. */
export function answerGet(
  path: string,
  answer: (request: Request) => Response | Promise<Response>,
) {
  const requests: Request[] = []
  server.use(
    http.get(url(path), ({ request }) => {
      requests.push(request)
      return answer(request)
    }),
  )
  return requests
}

export interface Uploaded {
  path: string
  key: string | null
  name: string
  draft: string | null
  /** The JSON of a document. */
  details: unknown
}

/** Answers every upload of one file to this path, and keeps what was sent. */
export function answerUpload(
  path: string,
  answer: (sent: Uploaded) => Response | Promise<Response>,
) {
  const sent: Uploaded[] = []
  server.use(
    http.post(url(path), async ({ request }) => {
      // Node's own form parser does not take the File of the test browser, so read the text.
      const text = await request.text()
      const one = {
        path: new URL(request.url).pathname,
        key: request.headers.get('Idempotency-Key'),
        name: /name="file"; filename="([^"]*)"/.exec(text)?.[1] ?? '',
        draft: /name="draft"\r\n\r\n([^\r]*)/.exec(text)?.[1] ?? null,
        details: JSON.parse(/name="details"\r\n\r\n([^\r]*)/.exec(text)?.[1] ?? 'null') as unknown,
      }
      sent.push(one)
      return answer(one)
    }),
  )
  return sent
}
