import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Me } from '@/features/identity/use-me'
import '@/test/areas'
import { setSession } from '@/test/clerk'
import { answerGet, refusal } from '@/test/server'
import { App } from './App'

vi.mock('@clerk/react', () => import('@/test/clerk'))

const ACME = { id: 'org-acme', name: 'Acme Service', roles: ['admin' as const] }

const SARA: Me = {
  user: { id: 'u1', display_name: 'Sara Khan', email: 'sara@example.test', emails_enabled: true },
  organizations: [ACME],
  active_organization_id: ACME.id,
  roles: ['admin'],
  permissions: ['user:manage'],
  customer_accounts: [],
  technician_profile_id: null,
  chat_areas: [],
}

let requests: Request[] = []

function answer(body: Me) {
  requests = answerGet('/me', () => Response.json(body))
}

function open(path: string) {
  window.history.replaceState(null, '', path)
  return render(<App publishableKey="pk_test_made_up" />)
}

beforeEach(() => {
  requests = []
  setSession({})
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
    expect(requests).toHaveLength(0)
  })

  it('comes back to the page of a link in an email', async () => {
    open('/customer/complaints/c1?from=email')

    expect(await screen.findByText('Clerk sign-in form')).toBeInTheDocument()
    expect(new URLSearchParams(window.location.search).get('redirect_url')).toBe(
      `${window.location.origin}/customer/complaints/c1?from=email`,
    )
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
  it('opens the area of the role, and sends the session token', async () => {
    answer(SARA)
    setSession({ userId: 'user_1' })
    open('/')

    expect(await screen.findByRole('heading', { name: 'Overview' })).toBeInTheDocument()
    expect(window.location.pathname).toBe('/admin')
    expect(screen.getByText('Acme Service')).toBeInTheDocument()
    expect(requests[0]?.headers.get('Authorization')).toBe('Bearer token-of-user_1')
    expect(requests[0]?.headers.has('X-Organization-Id')).toBe(false)
  })

  it.each([
    ['ACCOUNT_NOT_PROVISIONED', 403, 'Your account is not set up yet'],
    ['ACCOUNT_DISABLED', 403, 'Your account is switched off'],
    ['ORGANIZATION_ACCESS_DENIED', 403, 'You have no access to an organization'],
    ['AUTHENTICATION_REQUIRED', 401, 'Your session could not be confirmed'],
  ])('%s is explained, not retried, and can be left', async (code, status, title) => {
    const asked = answerGet('/me', () => refusal(status, code))
    setSession({ userId: 'user_1' })
    open('/')

    expect(await screen.findByRole('heading', { name: title })).toBeInTheDocument()
    expect(screen.getByText('Reference: req-1')).toBeInTheDocument()
    expect(asked).toHaveLength(1)

    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    expect(await screen.findByText('Clerk sign-in form')).toBeInTheDocument()
  })

  it('does not lead the next person to the page of the last one', async () => {
    answerGet('/me', () => refusal(403, 'ACCOUNT_DISABLED'))
    setSession({ userId: 'user_1' })
    open('/admin/complaints')
    await userEvent.click(await screen.findByRole('button', { name: 'Sign out' }))

    expect(await screen.findByText('Clerk sign-in form')).toBeInTheDocument()
    expect(window.location.search).toBe('')
  })

  it('tries a server problem again', async () => {
    let calls = 0
    answerGet('/me', () => (calls++ === 0 ? Response.error() : Response.json(SARA)))
    setSession({ userId: 'user_1' })
    open('/')

    const options = { timeout: 3000 }
    expect(await screen.findByRole('heading', { name: 'Overview' }, options)).toBeInTheDocument()
  })

  it('never shows the last person to the next one', async () => {
    answer(SARA)
    setSession({ userId: 'user_1' })
    open('/admin/profile')
    await screen.findByText('sara@example.test')

    const next = answerGet('/me', () => new Promise(() => {}))
    act(() => setSession({ userId: 'user_2' }))

    await waitFor(() => expect(screen.queryByText('sara@example.test')).not.toBeInTheDocument())
    await waitFor(() =>
      expect(next[0]?.headers.get('Authorization')).toBe('Bearer token-of-user_2'),
    )
  })
})
