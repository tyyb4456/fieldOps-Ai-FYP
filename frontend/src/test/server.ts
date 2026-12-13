import { http, HttpResponse, type JsonBodyType } from 'msw'
import { setupServer } from 'msw/node'
import type { Schemas } from '@/lib/api/client'

/** The API in tests. A request that a test did not expect fails the test. */
export const server = setupServer()

export const url = (path: string) => `*/api/v1${path}`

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
