import { act, renderHook, waitFor } from '@testing-library/react'
import { QueryClientProvider, useQuery } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import type { ReactNode } from 'react'
import { createApi, send } from '@/lib/api/client'
import { messageOf } from '@/lib/api/errors'
import { refusal, server, url } from '@/test/server'
import { createQueryClient } from './query-client'
import { useAction } from './use-action'

const api = createApi({ getToken: async () => 'token', organizationId: 'org-1' })

const NOTE = { id: 'n1' }
let keys: (string | null)[] = []
let loads = 0

/** A change, and a query whose data it makes old. */
function renderNote(answers: (() => Response)[]) {
  keys = []
  loads = 0
  let call = 0
  server.use(
    http.post(url('/complaints/:id/notes'), ({ request }) => {
      keys.push(request.headers.get('Idempotency-Key'))
      return (answers[call++] ?? answers.at(-1)!)()
    }),
  )
  const client = createQueryClient()
  // The waiting time between two tries is not what is tested here.
  client.setDefaultOptions({
    ...client.getDefaultOptions(),
    mutations: { ...client.getDefaultOptions().mutations, retryDelay: 1 },
  })
  return renderHook(
    () => {
      useQuery({ queryKey: ['complaint'], queryFn: () => ++loads })
      return useAction((text: string, key) =>
        send(
          api.POST('/api/v1/complaints/{complaint_id}/notes', {
            params: { path: { complaint_id: 'c1' }, header: { 'Idempotency-Key': key } },
            body: { body: text },
          }),
        ),
      )
    },
    {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    },
  )
}

const saved = () => HttpResponse.json(NOTE, { status: 201 })
const broken = () => Response.error()

describe('useAction', () => {
  it('tries a broken connection again with the same key', async () => {
    const { result } = renderNote([broken, () => refusal(503, 'SERVICE_UNAVAILABLE'), saved])

    await act(() => result.current.mutateAsync('Hello'))

    expect(keys).toHaveLength(3)
    expect(new Set(keys).size).toBe(1)
    expect(keys[0]!.length).toBeGreaterThanOrEqual(8)
  })

  it('keeps the key when the person presses again, until an answer comes', async () => {
    const { result } = renderNote([broken, broken, broken, saved])

    await act(() => result.current.mutateAsync('Hello').catch(() => {}))
    await waitFor(() => expect(result.current.error?.code).toBe('NETWORK_ERROR'))
    await act(() => result.current.mutateAsync('Hello'))

    expect(keys).toHaveLength(4)
    expect(new Set(keys).size).toBe(1)
  })

  it('takes a new key for a new action', async () => {
    const { result } = renderNote([saved])

    await act(() => result.current.mutateAsync('Hello'))
    await act(() => result.current.mutateAsync('Hello'))

    expect(new Set(keys).size).toBe(2)
  })

  it('takes a new key for other input, also after a broken connection', async () => {
    const { result } = renderNote([broken, broken, broken, saved])

    await act(() => result.current.mutateAsync('Hello').catch(() => {}))
    await act(() => result.current.mutateAsync('Hello again'))

    expect(new Set(keys).size).toBe(2)
  })

  it('takes a new key for another file, and keeps it for the same one', async () => {
    const { result } = renderNote([broken, broken, broken, broken, broken, broken, saved])
    const file = (text: string) => ({ file: new File([text], 'a.csv') }) as unknown as string
    const first = file('one')

    await act(() => result.current.mutateAsync(first).catch(() => {}))
    await act(() => result.current.mutateAsync(first).catch(() => {}))
    expect(new Set(keys).size).toBe(1)
    await act(() => result.current.mutateAsync(file('two')))

    expect(new Set(keys).size).toBe(2)
  })

  it('keeps the key of a file that failed while another one is sent', async () => {
    const { result } = renderNote([broken, broken, broken, saved, saved])
    const file = (text: string) => ({ file: new File([text], 'a.jpg') }) as unknown as string
    const [first, second] = [file('one'), file('two')]

    await act(() => result.current.mutateAsync(first).catch(() => {}))
    await act(() => result.current.mutateAsync(second))
    await act(() => result.current.mutateAsync(first))

    expect(keys).toHaveLength(5)
    expect(keys[4]).toBe(keys[0])
    expect(keys[3]).not.toBe(keys[0])
  })

  it('does not repeat a refusal, and the next try is a new action', async () => {
    const { result } = renderNote([() => refusal(422, 'VALIDATION_FAILED'), saved])

    await act(() => result.current.mutateAsync('Hello').catch(() => {}))
    expect(keys).toHaveLength(1)
    await act(() => result.current.mutateAsync('Hello'))

    expect(new Set(keys).size).toBe(2)
  })

  it.each([
    ['after a success', saved, 2],
    ['after a conflict', () => refusal(409, 'STALE_VERSION', { current_version: 4 }), 2],
    ['not after an input error', () => refusal(422, 'VALIDATION_FAILED'), 1],
  ])('loads the data again %s', async (_when, answer, expected) => {
    const { result } = renderNote([answer])
    await waitFor(() => expect(loads).toBe(1))

    await act(() => result.current.mutateAsync('Hello').catch(() => {}))

    expect(loads).toBe(expected)
  })

  it('explains a conflict and says that the new state is shown', async () => {
    const { result } = renderNote([() => refusal(409, 'STALE_VERSION', { current_version: 4 })])

    await act(() => result.current.mutateAsync('Hello').catch(() => {}))

    await waitFor(() => expect(result.current.error).not.toBeNull())
    expect(result.current.error!.details.current_version).toBe(4)
    expect(messageOf(result.current.error!)).toMatch(/Someone else changed this/)
  })
})
