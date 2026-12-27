import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Notification } from '@/features/notifications/queries'
import '@/test/areas'
import { emptyAdmin } from '@/test/admin'
import { emptyLists, ID, openAs } from '@/test/customer'
import { answerGet, answerPut, page, refusal } from '@/test/server'
import { emptyTechnician } from '@/test/technician'

vi.mock('@clerk/react', () => import('@/test/clerk'))

const one = (change: Partial<Notification> = {}): Notification => ({
  notification_id: 'n1',
  type: 'complaint_accepted',
  area: 'customer',
  complaint_id: ID,
  work_order_id: null,
  review_id: null,
  reference: 'FO-7',
  closes_at: null,
  created_at: '2026-12-01T09:00:00Z',
  read_at: null,
  ...change,
})
const read = { read_at: '2026-12-01T10:00:00Z' }

/** The answers follow what was marked, like the backend. */
function inbox(items: Notification[]) {
  let now = items
  const unread = () => now.filter(({ read_at }) => !read_at).length
  answerGet('/notifications', () => page(now))
  answerGet('/notifications/unread', () => Response.json({ unread: unread() }))
  const single = answerPut('/notifications/:id/read', () => {
    now = now.map((item, index) => (index === 0 ? { ...item, ...read } : item))
    return Response.json({ unread: unread() })
  })
  const all = answerPut('/notifications/read', () => {
    now = now.map((item) => ({ ...item, ...read }))
    return Response.json({ unread: 0 })
  })
  return { single, all }
}

const bell = (name: string) => screen.findByRole('link', { name })
const list = () => screen.findByRole('list', { name: 'Your notifications' })

beforeEach(() => {
  emptyAdmin()
  emptyTechnician()
  emptyLists()
})

describe('the bell', () => {
  it('has no number when everything was read, and says the number when not', async () => {
    const { unmount } = openAs('/customer')
    expect(await bell('Notifications')).toHaveAttribute('href', '/customer/notifications')
    unmount()

    answerGet('/notifications/unread', () => Response.json({ unread: 3 }))
    openAs('/customer')
    expect(await bell('Notifications 3 unread')).toHaveTextContent('3')
  })

  it('does not grow with a big number', async () => {
    answerGet('/notifications/unread', () => Response.json({ unread: 120 }))
    openAs('/customer')
    expect(await bell('Notifications 99+ unread')).toHaveTextContent('99+')
  })

  it('stays without a number when it cannot be loaded', async () => {
    answerGet('/notifications/unread', () => refusal(403, 'PERMISSION_DENIED'))
    openAs('/customer')
    expect(await bell('Notifications')).toBeVisible()
  })
})

describe('the list', () => {
  it('says when there is nothing', async () => {
    inbox([])
    openAs('/customer/notifications')

    expect(await screen.findByText('No notifications yet')).toBeVisible()
    expect(document.title).toBe('Notifications – FieldOps AI')
    expect(screen.queryByRole('button', { name: 'Mark all as read' })).not.toBeInTheDocument()
  })

  it('opens the complaint, and this one is read', async () => {
    const { single } = inbox([one(), one({ notification_id: 'n2', type: 'question_asked' })])
    answerGet('/complaints/:id', () => refusal(404, 'NOT_FOUND'))
    openAs('/customer/notifications')
    await bell('Notifications 2 unread')

    await userEvent.click(
      within(await list()).getByRole('link', { name: 'New: We accepted your complaint' }),
    )

    expect(window.location.pathname).toBe(`/customer/complaints/${ID}`)
    await bell('Notifications 1 unread')
    expect(single).toHaveLength(1)
  })

  it('does not mark what was read before', async () => {
    const { single } = inbox([one(read)])
    answerGet('/complaints/:id', () => refusal(404, 'NOT_FOUND'))
    openAs('/customer/notifications')

    await userEvent.click(
      within(await list()).getByRole('link', { name: 'We accepted your complaint' }),
    )

    expect(window.location.pathname).toBe(`/customer/complaints/${ID}`)
    expect(single).toHaveLength(0)
  })

  it.each([
    [
      'admin',
      { type: 'report_submitted', review_id: 'r1', complaint_id: ID },
      'New: Check a report',
      '/admin/reviews/r1',
    ],
    [
      'admin',
      { type: 'job_blocked', complaint_id: ID },
      'New: A technician cannot go on',
      `/admin/complaints/${ID}`,
    ],
    [
      'technician',
      { type: 'job_assigned', complaint_id: null, work_order_id: 'w1' },
      'New: You have a new job',
      '/technician/jobs/w1',
    ],
  ] as const)('leads the %s to the right place: %o', async (area, change, name, path) => {
    inbox([one({ area, ...change })])
    openAs(`/${area}/notifications`, { roles: [area] })

    expect(within(await list()).getByRole('link', { name })).toHaveAttribute('href', path)
  })

  it('says in a reminder when the complaint closes', async () => {
    inbox([
      one({ type: 'confirmation_reminder', closes_at: '2026-12-08T12:00:00Z' }),
      one({ notification_id: 'n2', type: 'question_reminder' }),
    ])
    openAs('/customer/notifications')

    const [fixed, question] = within(await list()).getAllByRole('listitem')
    expect(fixed).toHaveTextContent('Is it fixed? Please tell us')
    expect(fixed).toHaveTextContent('Without an answer, we close the complaint on 8 Dec 2026.')
    expect(question).toHaveTextContent('We are still waiting for your answer')
    expect(question).not.toHaveTextContent('we close')
  })

  it('has nothing to open for a job that was taken away', async () => {
    const { single } = inbox([
      one({ type: 'job_taken_away', area: 'technician', complaint_id: null }),
    ])
    openAs('/technician/notifications', { roles: ['technician'] })
    expect(within(await list()).queryByRole('link')).not.toBeInTheDocument()

    await userEvent.click(
      within(await list()).getByRole('button', { name: /This job is no longer yours/ }),
    )

    await waitFor(async () =>
      expect(within(await list()).queryByRole('button')).not.toBeInTheDocument(),
    )
    expect(single).toHaveLength(1)
    expect(await list()).toHaveTextContent('This job is no longer yours')
  })

  it('marks all up to the newest one on the screen', async () => {
    const { all } = inbox([one(), one({ notification_id: 'n2' })])
    openAs('/customer/notifications')

    await userEvent.click(await screen.findByRole('button', { name: 'Mark all as read' }))

    await bell('Notifications')
    expect(all.map(({ body }) => body)).toEqual([{ up_to: 'n1' }])
    expect(screen.queryByRole('button', { name: 'Mark all as read' })).not.toBeInTheDocument()
    expect(screen.getByRole('main')).toHaveFocus()
  })

  it('says it when marking did not work', async () => {
    inbox([one()])
    answerPut('/notifications/read', () => refusal(500, 'INTERNAL_ERROR'))
    openAs('/customer/notifications')

    await userEvent.click(await screen.findByRole('button', { name: 'Mark all as read' }))

    expect(await screen.findByText(/problem on our side/)).toBeVisible()
  })

  it('has all roles of a person, and names them', async () => {
    inbox([
      one({ type: 'complaint_reported', area: 'admin', review_id: 'r1' }),
      one({ notification_id: 'n2' }),
    ])
    openAs('/admin/notifications', { roles: ['admin', 'customer'] })

    const [first, second] = within(await list()).getAllByRole('listitem')
    expect(first).toHaveTextContent('FO-7 · Admin')
    expect(second).toHaveTextContent('FO-7 · Customer')
    // It leads into the other area.
    expect(within(second!).getByRole('link')).toHaveAttribute('href', `/customer/complaints/${ID}`)
  })
})
