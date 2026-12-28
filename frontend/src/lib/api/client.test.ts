import { http, HttpResponse } from 'msw'
import { refusal, server, url } from '@/test/server'
import { createApi, send } from './client'
import { worthRetrying } from '@/lib/query/query-client'
import { ApiError, messageOf } from './errors'

const api = createApi({ getToken: async () => 'token', organizationId: 'org-1' })
const load = () => send(api.GET('/api/v1/complaints', { params: { query: { state: 'open' } } }))
const failure = () =>
  load().then(
    () => null,
    (error: unknown) => error as ApiError,
  )

describe('the typed client', () => {
  it('sends who it is, the organization, and the filters', async () => {
    let request: Request | undefined
    server.use(
      http.get(url('/complaints'), (call) => {
        request = call.request
        return HttpResponse.json({ items: [], next_cursor: null })
      }),
    )

    expect(await load()).toEqual({ items: [], next_cursor: null })
    expect(request?.headers.get('Authorization')).toBe('Bearer token')
    expect(request?.headers.get('X-Organization-Id')).toBe('org-1')
    expect(new URL(request!.url).search).toBe('?state=open')
  })

  it('an answer without content is no error', async () => {
    server.use(
      http.delete(url('/technician/time-off/:id'), () => new Response(null, { status: 204 })),
    )
    const cancel = api.DELETE('/api/v1/technician/time-off/{time_off_id}', {
      params: { path: { time_off_id: 'o1' } },
    })
    await expect(send(cancel)).resolves.toBeUndefined()
  })

  it('keeps what the backend says about an error', async () => {
    const fields = [{ field: 'query.state', problem: 'Wrong' }]
    server.use(http.get(url('/complaints'), () => refusal(422, 'VALIDATION_FAILED', { fields })))

    expect(await failure()).toMatchObject({
      status: 422,
      code: 'VALIDATION_FAILED',
      requestId: 'req-1',
      details: { fields },
      isTemporary: false,
    })
  })

  it.each([
    ['no connection', () => Response.error(), 'NETWORK_ERROR'],
    ['a page instead of data', () => new Response('<html>'), 'UNKNOWN_ERROR'],
    ['a broken proxy', () => new Response('Bad gateway', { status: 502 }), 'UNKNOWN_ERROR'],
  ])('%s is an error that can be tried again', async (_name, answer, code) => {
    server.use(http.get(url('/complaints'), answer))

    const error = await failure()

    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ code, isTemporary: true })
    expect(messageOf(error!)).toMatch(/Try again|try again/)
  })

  it('says when to try again after too many requests', async () => {
    const text = 'Too many searches in one minute. Try again in 40 seconds.'
    server.use(
      http.get(url('/complaints'), () =>
        refusal(429, 'RATE_LIMITED', { remaining: 0, retry_after_seconds: 40 }, text),
      ),
    )
    const error = (await failure())!
    expect(error).toMatchObject({ isTooMany: true, isTemporary: true })
    expect(messageOf(error)).toBe(text)
    // More of them at once would only be refused too.
    expect(worthRetrying(0, error)).toBe(false)
  })

  it.each([
    [{ 'Retry-After': '1' }, 'in 1 second.'],
    [{ 'Retry-After': '120' }, 'in 2 minutes.'],
    [{}, 'in a minute.'],
  ])('also when a proxy refuses it: %o', async (headers, when) => {
    server.use(
      http.get(
        url('/complaints'),
        () => new Response('<html>', { status: 429, headers: headers as HeadersInit }),
      ),
    )
    expect(messageOf((await failure())!)).toBe(
      `Too many requests in a short time. Try again ${when}`,
    )
  })
})

describe('the local sign-in', () => {
  it('is not part of the real app', () => {
    const files = import.meta.glob(['/src/**/*.{ts,tsx}', '/vite.config.ts', '/index.html'], {
      query: '?raw',
      import: 'default',
      eager: true,
    })
    const guilty = Object.entries(files)
      .filter(([path]) => !path.endsWith('client.test.ts'))
      .filter(([, text]) => String(text).includes('local-sign-in'))

    expect(Object.keys(files).length).toBeGreaterThan(10)
    expect(guilty).toEqual([])
  })
})
