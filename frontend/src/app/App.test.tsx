import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Me } from '@/features/identity/use-me'
import { setSession } from '@/test/clerk'
import { App } from './App'

vi.mock('@clerk/react', () => import('@/test/clerk'))

const ACME = { id: 'org-acme', name: 'Acme Service', roles: ['admin' as const] }
const GLOBEX = { id: 'org-globex', name: 'Globex', roles: ['customer' as const] }

const SARA: Me = {
  user: { id: 'u1', display_name: 'Sara Khan', email: 'sara@example.test' },
  organizations: [ACME],
  active_organization_id: ACME.id,
  roles: ['admin'],
  permissions: ['user:manage'],
  customer_accounts: [],
  technician_profile_id: null,
}

const fetchMock = vi.fn<typeof fetch>()

function answer(body: unknown, status = 200) {
  fetchMock.mockImplementation(async () => Response.json(body, { status }))
}

const refuse = (code: string, status = 403) =>
  answer({ error: { code, message: 'From the server', request_id: 'req-1' } }, status)

function headersOfCall(index: number) {
  return fetchMock.mock.calls[index]?.[1]?.headers as Headers
}

function open(path: string) {
  window.history.replaceState(null, '', path)
  return render(<App publishableKey="pk_test_made_up" />)
}

beforeEach(() => {
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
  setSession({})
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('configuration', () => {
  it('explains a missing publishable key instead of failing', () => {
    render(<App />)

    expect(screen.getByRole('alert')).toHaveTextContent('VITE_CLERK_PUBLISHABLE_KEY')
  })
})

describe('signed out', () => {
  it('shows the sign-in form and loads no data', async () => {
    open('/')

    expect(await screen.findByText('Clerk sign-in form')).toBeInTheDocument()
    expect(window.location.pathname).toBe('/sign-in')
    expect(screen.queryByText(/sign up|create/i)).not.toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('waits for Clerk before it decides', () => {
    setSession({ isLoaded: false })
    open('/')

    expect(screen.getByRole('status')).toHaveTextContent('Loading')
    expect(window.location.pathname).toBe('/')
  })

  it('says so when Clerk cannot be loaded', () => {
    setSession({ isLoaded: false, failed: true })
    open('/sign-in')

    expect(screen.getByRole('alert')).toHaveTextContent('Sign-in is not available')
  })
})

describe('invitation link', () => {
  it.each([
    ['?__clerk_ticket=t&__clerk_status=sign_up', 'Clerk sign-up form'],
    ['?__clerk_ticket=t&__clerk_status=sign_in', 'Clerk sign-in form'],
    ['?__clerk_ticket=t', 'Clerk sign-up form'],
    ['/continue', 'Clerk sign-up form'],
    ['?__clerk_status=complete', 'This invitation was already accepted'],
    ['', 'You need an invitation'],
  ])('%s shows "%s"', (suffix, text) => {
    open(`/accept-invitation${suffix}`)

    expect(screen.getByText(text)).toBeInTheDocument()
  })

  it('does not accept it for the person who happens to be signed in', async () => {
    setSession({ userId: 'user_1', email: 'other@example.test' })
    open('/accept-invitation?__clerk_ticket=t&__clerk_status=sign_up')
    expect(screen.getByText(/other@example.test/)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }))

    expect(await screen.findByText('Clerk sign-up form')).toBeInTheDocument()
  })

  it('keeps the form while the person becomes signed in', () => {
    open('/accept-invitation?__clerk_ticket=t&__clerk_status=sign_up')

    act(() => setSession({ userId: 'user_1', email: 'sara@example.test' }))

    expect(screen.getByText('Clerk sign-up form')).toBeInTheDocument()
  })
})

describe('signed in', () => {
  it('shows the profile and role, and sends the session token', async () => {
    answer(SARA)
    setSession({ userId: 'user_1' })
    open('/')

    expect(await screen.findByRole('heading', { name: 'Sara Khan' })).toBeInTheDocument()
    expect(screen.getByText('Acme Service')).toBeInTheDocument()
    expect(screen.getByText('Admin')).toBeInTheDocument()
    expect(fetchMock.mock.calls[0]?.[0]).toBe('/api/v1/me')
    expect(headersOfCall(0).get('Authorization')).toBe('Bearer token-of-user_1')
    expect(headersOfCall(0).has('X-Organization-Id')).toBe(false)
  })

  it('lets a person with two organizations choose', async () => {
    const both = { ...SARA, organizations: [ACME, GLOBEX] }
    answer({ ...both, active_organization_id: null, roles: [], permissions: [] })
    setSession({ userId: 'user_1' })
    open('/')
    const globex = await screen.findByRole('button', { name: /Globex/ })

    answer({ ...both, active_organization_id: GLOBEX.id, roles: ['customer'] })
    await userEvent.click(globex)

    expect(await screen.findByText('Role')).toBeInTheDocument()
    expect(headersOfCall(1).get('X-Organization-Id')).toBe(GLOBEX.id)
  })

  it.each([
    ['ACCOUNT_NOT_PROVISIONED', 403, 'Your account is not set up yet'],
    ['ACCOUNT_DISABLED', 403, 'Your account is switched off'],
    ['ORGANIZATION_ACCESS_DENIED', 403, 'You have no access to an organization'],
    ['AUTHENTICATION_REQUIRED', 401, 'Your session could not be confirmed'],
  ])('%s is explained, not retried, and can be left', async (code, status, title) => {
    refuse(code, status)
    setSession({ userId: 'user_1' })
    open('/')

    expect(await screen.findByRole('heading', { name: title })).toBeInTheDocument()
    expect(screen.getByText('Reference: req-1')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledTimes(1)

    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    expect(await screen.findByText('Clerk sign-in form')).toBeInTheDocument()
  })

  it('tries a server problem again', async () => {
    fetchMock.mockRejectedValueOnce(new TypeError('offline'))
    fetchMock.mockImplementationOnce(async () => Response.json(SARA))
    setSession({ userId: 'user_1' })
    open('/')

    const options = { timeout: 3000 }
    expect(await screen.findByRole('heading', { name: 'Sara Khan' }, options)).toBeInTheDocument()
  })

  it('never shows the last person to the next one', async () => {
    answer(SARA)
    setSession({ userId: 'user_1' })
    open('/')
    await screen.findByRole('heading', { name: 'Sara Khan' })

    fetchMock.mockImplementation(() => new Promise(() => {}))
    act(() => setSession({ userId: 'user_2' }))

    await waitFor(() => expect(screen.queryByText('Sara Khan')).not.toBeInTheDocument())
    expect(headersOfCall(1).get('Authorization')).toBe('Bearer token-of-user_2')
  })
})
