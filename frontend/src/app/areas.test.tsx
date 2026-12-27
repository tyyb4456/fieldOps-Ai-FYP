import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Me, Role } from '@/features/identity/use-me'
import '@/test/areas'
import { setSession } from '@/test/clerk'
import { answerGet, page } from '@/test/server'
import { App } from './App'

vi.mock('@clerk/react', () => import('@/test/clerk'))

const ACME = 'org-acme'
const GLOBEX = 'org-globex'

/** Like the backend: the header chooses one of the person's organizations. */
function person(organizations: Record<string, Role[]>, chat_areas: Role[] = []) {
  const ids = Object.keys(organizations)
  return answerGet('/me', (request) => {
    const wanted = request.headers.get('X-Organization-Id')
    if (wanted && !ids.includes(wanted)) {
      return Response.json({ error: { code: 'ORGANIZATION_ACCESS_DENIED' } }, { status: 403 })
    }
    const active = wanted ?? (ids.length === 1 ? ids[0]! : null)
    const roles = active ? organizations[active]! : []
    const me: Me = {
      user: { id: 'u1', display_name: 'Sam Lee', email: 'sam@example.test', emails_enabled: true },
      organizations: ids.map((id) => ({ id, name: NAMES[id]!, roles: organizations[id]! })),
      active_organization_id: active,
      roles,
      permissions: [],
      customer_accounts: roles.includes('customer') ? [{ id: 'a1', name: 'Green Hotel' }] : [],
      technician_profile_id: null,
      chat_areas,
    }
    return Response.json(me)
  })
}

const NAMES: Record<string, string> = { [ACME]: 'Acme Service', [GLOBEX]: 'Globex' }

function open(path: string) {
  window.history.replaceState(null, '', path)
  return render(<App publishableKey="pk_test_made_up" />)
}

const heading = (name: string) => screen.findByRole('heading', { level: 1, name })
const links = (navigation: string) =>
  within(screen.getByRole('navigation', { name: navigation }))
    .getAllByRole('link')
    .map((link) => link.textContent)

beforeEach(() => {
  setSession({ userId: 'user_1' })
  // What the homes load. This file is about the shell around them.
  for (const path of ['/complaints', '/information-requests', '/work-orders/assigned'])
    answerGet(path, () => page([]))
})

describe('one role', () => {
  it.each([
    ['customer', '/customer', 'Home', ['Home', 'Complaints', 'Profile']],
    [
      'admin',
      '/admin',
      'Overview',
      ['Overview', 'Reviews', 'Complaints', 'Setup', 'Knowledge', 'Profile'],
    ],
    ['technician', '/technician', 'My jobs', ['My jobs', 'Knowledge', 'Profile']],
  ] as const)('%s has an area and navigation', async (role, path, title, navigation) => {
    person({ [ACME]: [role] })
    open('/')

    await heading(title)

    expect(window.location.pathname).toBe(path)
    expect(document.title).toBe(`${title} – FieldOps AI`)
    expect(links('Main')).toEqual(navigation)
    expect(screen.getByRole('link', { name: title })).toHaveAttribute('aria-current', 'page')
    expect(screen.queryByRole('navigation', { name: 'Switch role' })).not.toBeInTheDocument()
  })

  it.each([
    ['customer', ['Home', 'Conversations', 'Complaints', 'Profile']],
    ['admin', ['Overview', 'Reviews', 'Complaints', 'Assistant', 'Setup', 'Knowledge', 'Profile']],
    ['technician', ['My jobs', 'Assistant', 'Knowledge', 'Profile']],
  ] as const)('%s also has the chat when somebody answers there', async (role, navigation) => {
    person({ [ACME]: [role] }, [role])
    open('/')

    await screen.findByRole('navigation', { name: 'Main' })
    expect(links('Main')).toEqual(navigation)
  })

  it('shows the chat only in the areas where somebody answers', async () => {
    person({ [ACME]: ['admin', 'customer'] }, ['customer'])
    open('/customer')
    await heading('Home')
    expect(links('Main')).toContain('Conversations')

    await userEvent.click(screen.getByRole('link', { name: 'Admin' }))

    await heading('Overview')
    expect(links('Main')).not.toContain('Assistant')
  })

  it('has the profile of an admin on top of a phone, where the bottom has no room', async () => {
    person({ [ACME]: ['admin'] }, ['admin'])
    open('/admin')
    await heading('Overview')

    const [onTop, below] = screen.getAllByRole('link', { name: 'Profile' })
    expect(onTop).toHaveClass('md:hidden')
    expect(below!.closest('li')).toHaveClass('max-md:hidden')
    await userEvent.click(onTop!)
    await heading('Profile')
  })

  it.each([
    ['customer', '/admin/reviews'],
    ['customer', '/technician'],
    ['technician', '/admin'],
    ['technician', '/customer/complaints'],
    ['admin', '/customer'],
    ['admin', '/technician'],
  ] as const)('%s cannot use %s', async (role, path) => {
    person({ [ACME]: [role] })
    open(path)

    await heading('This page is not for you')
    expect(screen.queryByRole('navigation', { name: 'Main' })).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('link', { name: 'Go to your home' }))
    await waitFor(() => expect(window.location.pathname).toBe(`/${role}`))
  })

  it('finds nothing at a wrong address, inside and outside an area', async () => {
    person({ [ACME]: ['admin'] })
    const { unmount } = open('/admin/nothing')
    await heading('Page not found')
    expect(screen.getByRole('navigation', { name: 'Main' })).toBeInTheDocument()
    unmount()

    open('/nothing')
    await heading('Page not found')
  })

  it('moves the focus to the new page', async () => {
    person({ [ACME]: ['admin'] })
    open('/admin')
    await heading('Overview')
    expect(document.body).toHaveFocus()

    await userEvent.click(screen.getByRole('link', { name: 'Reviews' }))

    await heading('Reviews')
    expect(screen.getByRole('main')).toHaveFocus()
  })
})

describe('several roles', () => {
  it('starts with the staff work, and comes back to the area used last', async () => {
    person({ [ACME]: ['customer', 'admin'] })
    const { unmount } = open('/')
    await heading('Overview')
    expect(links('Switch role')).toEqual(['Admin', 'Customer'])

    await userEvent.click(screen.getByRole('link', { name: 'Customer' }))
    await heading('Home')
    unmount()
    open('/')

    await heading('Home')
  })
})

describe('no role', () => {
  it('says so and lets the person leave', async () => {
    person({ [ACME]: [] })
    open('/admin')

    await heading('You have no role yet')
    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }))

    expect(await screen.findByText('Clerk sign-in form')).toBeInTheDocument()
  })
})

describe('several organizations', () => {
  it('asks first, keeps the address, and remembers the choice for this tab', async () => {
    const asked = person({ [ACME]: ['admin'], [GLOBEX]: ['customer'] })
    const { unmount } = open('/customer/complaints')
    await heading('Choose an organization')

    await userEvent.click(screen.getByRole('button', { name: /Globex/ }))
    await heading('Complaints')
    expect(asked.at(-1)?.headers.get('X-Organization-Id')).toBe(GLOBEX)
    unmount()
    open('/customer/complaints')

    await heading('Complaints')
  })

  it('starts at the home of the other one after switching', async () => {
    const asked = person({ [ACME]: ['admin'], [GLOBEX]: ['customer'] })
    open('/admin/profile')
    await userEvent.click(await screen.findByRole('button', { name: /Acme/ }))
    await heading('Profile')

    await userEvent.click(screen.getByRole('button', { name: /Globex/ }))

    await heading('Home')
    expect(window.location.pathname).toBe('/customer')
    expect(asked.at(-1)?.headers.get('X-Organization-Id')).toBe(GLOBEX)
    expect(screen.queryByText('Acme Service')).not.toBeInTheDocument()
  })

  it('asks again when the chosen one is gone', async () => {
    person({ [ACME]: ['admin'], [GLOBEX]: ['customer'] })
    const { unmount } = open('/')
    await userEvent.click(await screen.findByRole('button', { name: /Globex/ }))
    await heading('Home')
    unmount()

    person({ [ACME]: ['admin'], other: ['admin'] })
    open('/')

    await heading('Choose an organization')
  })

  it('forgets the choice on sign-out', async () => {
    person({ [ACME]: ['admin'], [GLOBEX]: ['customer'] })
    open('/')
    await userEvent.click(await screen.findByRole('button', { name: /Globex/ }))
    await heading('Home')
    expect(sessionStorage).toHaveLength(1)

    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }))

    await screen.findByText('Clerk sign-in form')
    expect(sessionStorage).toHaveLength(0)
  })

  it('does not give one person the choice of another', async () => {
    person({ [ACME]: ['admin'], [GLOBEX]: ['customer'] })
    const { unmount } = open('/')
    await userEvent.click(await screen.findByRole('button', { name: /Globex/ }))
    await heading('Home')
    unmount()

    setSession({ userId: 'user_2' })
    open('/')

    await heading('Choose an organization')
  })
})

it('says when the connection is gone', async () => {
  person({ [ACME]: ['technician'] })
  open('/')
  await heading('My jobs')
  expect(screen.queryByText(/You are offline/)).not.toBeInTheDocument()

  const online = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
  window.dispatchEvent(new Event('offline'))

  expect(await screen.findByText(/You are offline/)).toBeInTheDocument()
  online.mockRestore()
})
