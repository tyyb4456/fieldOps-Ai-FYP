import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Role } from '@/features/identity/use-me'
import { emptyAdmin, JOB_ID } from '@/test/admin'
import { CHAT_ID, chatPath, conversation, FakeChat, message } from '@/test/chat'
import { complaint, emptyLists, heading, ID, openAs } from '@/test/customer'
import { press } from '@/test/dialog'
import { setWide } from '@/test/screen'
import { answerGet, answerPost, page, refusal } from '@/test/server'
import { emptyTechnician, job } from '@/test/technician'

vi.mock('@clerk/react', () => import('@/test/clerk'))

const open = (path: string, role: Role, chat = true) =>
  openAs(path, { roles: [role], accounts: [], chat })

describe('the list', () => {
  it.each([
    ['customer', 'Conversations', 'No conversations yet'],
    ['admin', 'Assistant', 'No chats yet'],
    ['technician', 'Assistant', 'No chats yet'],
  ] as const)('is called right and can be empty for the role %s', async (role, name, empty) => {
    answerGet('/conversations', () => page([]))
    open(`/${role}/conversations`, role)

    await heading(name)
    expect(await screen.findByText(empty)).toBeInTheDocument()
    expect(screen.getByRole('link', { name })).toHaveAttribute('aria-current', 'page')
    // A customer does not chat about anything, but about a problem.
    const newChat = screen.queryByRole('button', { name: 'New chat' })
    if (role === 'customer') expect(newChat).toBeNull()
    else expect(newChat).toBeInTheDocument()
  })

  it('shows the name, the last message, and what the chat is about', async () => {
    const asked = answerGet('/conversations', () =>
      page([
        conversation({
          title: 'Cellar',
          last_message_preview: 'It is wet.',
          linked_complaint_reference: 'FO-7',
        }),
        conversation({ conversation_id: 'two', title: 'Complaint FO-8' }),
      ]),
    )
    open('/admin/conversations', 'admin')

    const items = within(await screen.findByRole('list', { name: 'Your chats' })).getAllByRole(
      'listitem',
    )
    expect(items[0]).toHaveTextContent(/Cellar.*It is wet\..*FO-7 · /)
    expect(items[1]).toHaveTextContent(/Complaint FO-8.*No messages yet/)
    expect(screen.getByRole('link', { name: 'Cellar' })).toHaveAttribute('href', chatPath('admin'))
    expect(new URL(asked[0]!.url).searchParams.get('area')).toBe('admin')
  })

  it('searches, and says when nothing fits', async () => {
    const asked = answerGet('/conversations', (request) =>
      page(new URL(request.url).searchParams.get('q') ? [] : [conversation()]),
    )
    open('/admin/conversations', 'admin')
    await screen.findByRole('link', { name: 'New chat' })

    await userEvent.type(screen.getByRole('searchbox'), 'FO-99')

    expect(await screen.findByText('Nothing was found')).toBeInTheDocument()
    expect(new URL(asked.at(-1)!.url).searchParams.get('q')).toBe('FO-99')
    expect(window.location.search).toBe('?q=FO-99')
  })

  it('loads more, and tries again after an error', async () => {
    let isDown = true
    answerGet('/conversations', (request) => {
      if (isDown) return refusal(403, 'PERMISSION_DENIED')
      return new URL(request.url).searchParams.get('cursor')
        ? page([conversation({ conversation_id: 'two', title: 'The second' })])
        : page([conversation({ title: 'The first' })], 'next')
    })
    open('/admin/conversations', 'admin')
    await screen.findByText('This could not be loaded')
    isDown = false
    await press('Try again')
    await screen.findByRole('link', { name: 'The first' })

    await press('Load more')

    expect(await screen.findByRole('link', { name: 'The second' })).toBeInTheDocument()
  })

  it('does not exist while the chat is off', async () => {
    const asked = answerGet('/conversations', () => page([]))
    open('/customer/conversations', 'customer', false)

    await heading('Page not found')
    expect(asked).toHaveLength(0)
  })
})

describe('on a desktop', () => {
  it('has the list beside the chat, and keeps the search when another one is opened', async () => {
    setWide(true)
    new FakeChat({ title: 'Cellar' }, [message()])
    open('/admin/conversations?q=Ce', 'admin')
    await heading('Assistant')
    expect(await screen.findByText('Choose a chat from the list.')).toBeInTheDocument()

    await userEvent.click(await screen.findByRole('link', { name: 'Cellar' }))

    expect(await screen.findByRole('heading', { level: 2, name: 'Cellar' })).toBeInTheDocument()
    expect(await screen.findByText('An old question.')).toBeInTheDocument()
    expect(window.location.pathname + window.location.search).toBe(`${chatPath('admin')}?q=Ce`)
    expect(screen.getByRole('searchbox')).toHaveValue('Ce')
    expect(screen.getByRole('link', { name: 'Cellar' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('region', { name: 'Cellar' })).toHaveFocus()
    expect(screen.queryByRole('link', { name: /^Back to/ })).toBeNull()
    await waitFor(() => expect(document.title).toBe('Cellar – FieldOps AI'))
  })
})

describe('from a complaint and a job', () => {
  beforeEach(() => {
    emptyAdmin()
    emptyTechnician()
    emptyLists()
    answerGet('/complaints/:id', () => Response.json(complaint()))
    answerGet('/work-orders/:id', () => Response.json(job()))
  })

  const places = [
    [
      'customer',
      `/customer/complaints/${ID}`,
      'Chat about this complaint',
      { scope: 'complaint', complaint_id: ID, area: 'customer' },
    ],
    [
      'admin',
      `/admin/complaints/${ID}`,
      'Chat about this complaint',
      { scope: 'complaint', complaint_id: ID, area: 'admin' },
    ],
    [
      'technician',
      `/technician/jobs/${JOB_ID}`,
      'Ask about this job',
      { scope: 'work_order', work_order_id: JOB_ID, area: 'technician' },
    ],
  ] as const

  it.each(places)('opens the chat for the role %s', async (role, path, button, body) => {
    new FakeChat({ area: role, title: 'About it' })
    const sent = answerPost('/conversations', () =>
      Response.json(conversation({ area: role, title: 'About it' })),
    )
    open(path, role)

    await userEvent.click(await screen.findByRole('button', { name: button }))

    await heading('About it')
    expect(window.location.pathname).toBe(chatPath(role, CHAT_ID))
    expect(sent).toEqual([{ key: expect.any(String), body }])
  })

  it.each(places)(
    'shows nothing to the role %s while the chat is off',
    async (role, path, name) => {
      open(path, role, false)
      await heading(/FO-7|WO-3/)

      expect(screen.queryByRole('button', { name })).toBeNull()
      expect(screen.queryByRole('link', { name: /Conversations|Assistant/ })).toBeNull()
    },
  )

  it('says when the chat could not be opened, and stays there', async () => {
    answerPost('/conversations', () => refusal(403, 'PERMISSION_DENIED', {}, 'Not for you.'))
    open(`/admin/complaints/${ID}`, 'admin')

    await userEvent.click(await screen.findByRole('button', { name: 'Chat about this complaint' }))

    expect(await screen.findByText('Not for you.')).toBeInTheDocument()
    expect(window.location.pathname).toBe(`/admin/complaints/${ID}`)
  })
})
