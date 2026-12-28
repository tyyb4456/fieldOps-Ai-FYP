import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider, useQuery } from '@tanstack/react-query'
import { ApiError } from '@/lib/api/errors'
import { createQueryClient } from '@/lib/query/query-client'
import { ErrorBoundary } from './error-boundary'
import { QueryState } from './states'

vi.mock('@clerk/react', () => import('@/test/clerk'))

/** A list that loads in the given way. */
function show(load: () => Promise<string[]>) {
  const client = createQueryClient()
  client.setDefaultOptions({ queries: { retry: false } })
  function List() {
    const query = useQuery<string[], ApiError>({ queryKey: ['list'], queryFn: load })
    return (
      <QueryState query={query} isEmpty={(items) => items.length === 0} empty={<p>Nothing yet</p>}>
        {(items) => <p>{items.join(', ')}</p>}
      </QueryState>
    )
  }
  render(
    <QueryClientProvider client={client}>
      <List />
    </QueryClientProvider>,
  )
  return client
}

const offline = new ApiError(0, 'NETWORK_ERROR', 'No answer')

describe('QueryState', () => {
  it('shows that it loads', () => {
    show(() => new Promise(() => {}))

    expect(screen.getByRole('status')).toHaveTextContent('Loading')
  })

  it('shows what it found, or that there is nothing', async () => {
    show(async () => ['Pump'])
    expect(await screen.findByText('Pump')).toBeInTheDocument()
    show(async () => [])
    expect(await screen.findByText('Nothing yet')).toBeInTheDocument()
  })

  it('explains an error and tries again when asked', async () => {
    const load = vi.fn().mockRejectedValueOnce(offline).mockResolvedValueOnce(['Pump'])
    show(load)
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be reached')

    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))

    expect(await screen.findByText('Pump')).toBeInTheDocument()
  })

  it('keeps showing data when loading it again fails, and says that it may be old', async () => {
    const load = vi.fn().mockResolvedValueOnce(['Pump']).mockRejectedValueOnce(offline)
    const client = show(load)
    await screen.findByText('Pump')

    await act(() => client.invalidateQueries())

    expect(await screen.findByText(/may be out of date/)).toBeInTheDocument()
    expect(screen.getByText('Pump')).toBeInTheDocument()
  })

  it('keeps showing data after too many requests, and says when to try again', async () => {
    const text = 'Too many requests in a short time. Try again in 12 seconds.'
    const tooMany = new ApiError(429, 'RATE_LIMITED', text)
    const load = vi.fn().mockResolvedValueOnce(['Pump']).mockRejectedValueOnce(tooMany)
    const client = show(load)
    await screen.findByText('Pump')

    await act(() => client.invalidateQueries())

    expect(await screen.findByText(/Try again in 12 seconds/)).toBeInTheDocument()
    expect(screen.getByText('Pump')).toBeInTheDocument()
  })

  it('hides data that the person may not see any more', async () => {
    const gone = new ApiError(404, 'NOT_FOUND', 'This item was not found.')
    const load = vi.fn().mockResolvedValueOnce(['Pump']).mockRejectedValueOnce(gone)
    const client = show(load)
    await screen.findByText('Pump')

    await act(() => client.invalidateQueries())

    expect(await screen.findByRole('alert')).toHaveTextContent('This was not found')
    expect(screen.queryByText('Pump')).not.toBeInTheDocument()
  })

  it('offers to sign out when the session has ended', async () => {
    show(() => Promise.reject(new ApiError(401, 'AUTHENTICATION_REQUIRED', 'Sign in')))

    expect(await screen.findByRole('button', { name: 'Sign out' })).toBeInTheDocument()
  })
})

it('a fault in a page does not leave an empty screen', () => {
  const log = vi.spyOn(console, 'error').mockImplementation(() => {})
  const Broken = () => {
    throw new Error('a bug')
  }
  render(
    <ErrorBoundary>
      <Broken />
    </ErrorBoundary>,
  )

  expect(screen.getByRole('alert')).toHaveTextContent('This page stopped working')
  expect(screen.queryByText(/a bug/)).not.toBeInTheDocument()
  log.mockRestore()
})
