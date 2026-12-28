import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Invitation } from '@/features/admin/setup/queries'
import {
  contact,
  customer,
  invitation,
  openSetup,
  setupStatus,
  someSetup,
  technician,
} from '@/test/admin-setup'
import { heading } from '@/test/customer'
import { dialog, isClosed, press, send } from '@/test/dialog'
import { answerGet, answerPost, page, refusal } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

const NEW: Partial<Invitation> = { status: 'not_invited', allowed_actions: ['invite'] }
const kim = invitation({ ...NEW, id: 'm1', user_id: 'p1', name: 'Kim Lee' })
const ada = invitation({ ...NEW, id: 'm2', user_id: 'p2', name: 'Ada Noor', role: 'admin' })
const sent = invitation({
  id: 'm3',
  user_id: 'p3',
  name: 'Sam Roe',
  status: 'sent',
  invitation_id: 'i3',
  sent_at: '2026-12-01T10:00:00Z',
  expires_at: '2026-12-31T10:00:00Z',
  allowed_actions: ['resend', 'revoke'],
})
const failed = invitation({
  id: 'm4',
  user_id: 'p4',
  name: 'Eli Fox',
  status: 'failed',
  invitation_id: 'i4',
  problem: 'address_refused',
  allowed_actions: ['invite', 'resend'],
})

/** What the server has now. */
let people: Invitation[]
let requests: Request[]

beforeEach(() => {
  someSetup()
  people = [ada, failed, kim, sent]
  requests = answerGet('/admin/invitations', () => page(people))
})

const results = (...outcomes: [string, string][]) =>
  Response.json(
    { results: outcomes.map(([user_id, outcome]) => ({ user_id, outcome })) },
    { status: 202 },
  )
const lastQuery = () => new URL(requests.at(-1)!.url).searchParams
const row = (name: string) =>
  within(
    screen.getAllByRole('listitem').find((item) => within(item).queryByText(name)) as HTMLElement,
  )
const show = async (path = '') => {
  const shown = openSetup(`/invitations${path}`)
  await screen.findByRole('list', { name: 'Invitations' })
  return shown
}

describe('the invitations', () => {
  it('shows who waits, why it failed, and only what is allowed', async () => {
    await show()
    expect(lastQuery().getAll('status')).not.toContain('accepted')
    expect(lastQuery().getAll('status')).toContain('revoked')

    expect(row('Eli Fox').getByText(/did not accept this email address/)).toBeVisible()
    // Both would do the same.
    expect(row('Eli Fox').getByRole('button', { name: 'Send again: Eli Fox' })).toBeVisible()
    expect(row('Eli Fox').queryByRole('button', { name: /^Invite/ })).not.toBeInTheDocument()
    expect(row('Sam Roe').getByText(/The link works until/)).toBeVisible()
    expect(row('Sam Roe').queryByRole('checkbox')).not.toBeInTheDocument()
    expect(row('Kim Lee').getByRole('link', { name: 'Kim Lee' })).toHaveAttribute(
      'href',
      '/admin/setup/customers/c1',
    )
  })

  it('opens with the filter of an issue, and changes it', async () => {
    await show('?status=not_sent')
    expect(lastQuery().getAll('status')).toEqual(['not_invited', 'pending_send'])
    expect(screen.getByLabelText('Show')).toHaveValue('not_sent')

    await userEvent.selectOptions(screen.getByLabelText('Show'), 'Everybody')
    await userEvent.selectOptions(screen.getByLabelText('Role'), 'Technician')
    await waitFor(() => expect(lastQuery().get('role')).toBe('technician'))
    expect(lastQuery().has('status')).toBe(false)
  })

  it('invites several people at once, and names who got none', async () => {
    const posted = answerPost('/admin/invitations', () => {
      people = [failed, sent]
      return results(['p2', 'queued'], ['p4', 'queued'], ['p1', 'already_active'])
    })
    await show()
    expect(screen.queryByRole('button', { name: 'Invite selected' })).not.toBeInTheDocument()
    await press('Select all 3')
    expect(screen.getByText('3 selected')).toBeVisible()
    await press('Invite selected')
    expect(dialog().getByText('Invite 3 people?')).toBeVisible()
    await send('Send invitations')

    await isClosed()
    expect(posted).toHaveLength(1)
    expect(posted[0]!.body).toEqual({ user_ids: ['p2', 'p4', 'p1'] })
    expect(posted[0]!.key).toBeTruthy()
    expect(
      await screen.findByText(
        '2 people get an invitation. Not invited: Kim Lee can already sign in.',
      ),
    ).toBeVisible()
    // This one failed again, and is not marked any more.
    expect(screen.getByRole('checkbox', { name: /Eli Fox/ })).not.toBeChecked()
  })

  it('marks single people, and a contact person of two customers counts once', async () => {
    people = [kim, { ...kim, id: 'm9', customer_name: 'City Clinic' }, ada]
    await show()
    await userEvent.click(screen.getByRole('checkbox', { name: 'Select Kim Lee, City Clinic' }))
    expect(screen.getByText('1 selected')).toBeVisible()
    expect(screen.getByRole('checkbox', { name: 'Select Kim Lee, Green Hotel' })).toBeChecked()
    await press('Select all 2')
    await press('Select nobody')
    expect(screen.getByText('Select the people to invite.')).toBeVisible()
  })

  it('says how many more are possible, and keeps the choice', async () => {
    answerPost('/admin/invitations', () =>
      refusal(429, 'RATE_LIMITED', { remaining: 2 }, 'Too many invitations in one hour.'),
    )
    await show()
    await press('Select all 3')
    await press('Invite selected')
    await send('Send invitations')
    expect(
      await dialog().findByText('Too many invitations in one hour. 2 more are possible now.'),
    ).toBeVisible()
    await send('Close')
    expect(screen.getByText('3 selected')).toBeVisible()
  })

  it('sends again and withdraws', async () => {
    const again = answerPost('/admin/invitations/i3/resend', () =>
      Response.json({ invitation_id: 'i3' }, { status: 202 }),
    )
    const withdrawn = answerPost('/admin/invitations/i3/revoke', () =>
      Response.json({ invitation_id: 'i3' }),
    )
    await show()
    await press('Send again: Sam Roe')
    expect(dialog().getByText(/Older links stop working/)).toBeVisible()
    await send('Send again')
    await isClosed()
    expect(again).toHaveLength(1)

    await press('Withdraw: Sam Roe')
    await send('Withdraw')
    await isClosed()
    expect(withdrawn).toHaveLength(1)
    expect(withdrawn[0]!.key).not.toBe(again[0]!.key)
  })

  it('shows the latest state when somebody was faster', async () => {
    answerPost('/admin/invitations/i3/revoke', () => {
      people = [ada]
      return refusal(409, 'INVITATION_NOT_OPEN', {}, 'This invitation was already used.')
    })
    await show()
    await press('Withdraw: Sam Roe')
    await send('Withdraw')
    expect(
      await dialog().findByText('This invitation was already used. You now see the latest state.'),
    ).toBeVisible()
    expect(dialog().getByRole('button', { name: 'Withdraw' })).toBeDisabled()
    await send('Close')
    expect(screen.queryByText('Sam Roe')).not.toBeInTheDocument()
  })

  it('looks again by itself while an email is on its way', async () => {
    people = [{ ...kim, status: 'pending_send', allowed_actions: ['revoke'] }]
    await show()
    expect(screen.getByText(/goes out by itself/)).toBeVisible()
    people = [{ ...sent, id: 'm1', name: 'Kim Lee' }]
    expect(
      await screen.findByText(/The link works until/, undefined, { timeout: 4500 }),
    ).toBeVisible()
  })

  it('has nothing to press for somebody who may only look', async () => {
    people = [{ ...kim, allowed_actions: [] }]
    openSetup('/invitations', ['setup:read'])
    await screen.findByRole('list', { name: 'Invitations' })
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Invite|Select/ })).not.toBeInTheDocument()
  })

  it('says when nobody waits, when nobody was found, and when it failed', async () => {
    people = []
    const first = openSetup('/invitations')
    expect(await screen.findByText('Nobody is waiting')).toBeVisible()
    first.unmount()
    const second = openSetup('/invitations?status=failed')
    expect(await screen.findByText('Nobody was found')).toBeVisible()
    second.unmount()
    answerGet('/admin/invitations', () => refusal(403, 'FORBIDDEN'))
    openSetup('/invitations')
    expect(await screen.findByRole('alert')).toBeVisible()
  })
})

describe('where people are added', () => {
  it('invites a technician on their page', async () => {
    const one = { technician_id: 't1', customer_account_id: null, customer_name: null } as const
    let access = invitation({ ...NEW, ...one, name: 'Amir Raza', role: 'technician' })
    answerGet('/admin/technicians/:id', () => Response.json(technician({ invitation: access })))
    const posted = answerPost('/admin/invitations', () => {
      access = { ...access, status: 'pending_send', allowed_actions: ['revoke'] }
      return results(['p1', 'queued'])
    })
    openSetup('/technicians/t1')
    await heading('Amir Raza')
    await press('Invite: Amir Raza')
    await send('Send invitation')
    await isClosed()
    expect(posted[0]!.body).toEqual({ user_ids: ['p1'] })
    expect(await screen.findByText('Amir Raza gets an invitation.')).toBeVisible()
    expect(screen.getByText('Invitation not sent yet')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Withdraw: Amir Raza' })).toBeVisible()
  })

  it('shows why the invitation of a contact person failed, and sends it again', async () => {
    const broken = { ...failed, user_id: 'p1', problem: 'service_unavailable' as const }
    answerGet('/admin/customers/:id', () => Response.json(customer()))
    answerGet('/admin/customers/:id/contacts', () =>
      page([contact({ name: 'Eli Fox', invitation_status: 'failed', invitation: broken })]),
    )
    const again = answerPost('/admin/invitations/i4/resend', () =>
      Response.json({ invitation_id: 'i4' }, { status: 202 }),
    )
    openSetup('/customers/c1')
    expect(await screen.findByText(/did not answer for a long time/)).toBeVisible()
    await press('Send again: Eli Fox')
    await send('Send again')
    await isClosed()
    expect(again).toHaveLength(1)
  })

  it('says after a restore that an invitation may have been sent', async () => {
    const unclear = { ...failed, user_id: 'p1', problem: 'unclear' as const }
    answerGet('/admin/customers/:id', () => Response.json(customer()))
    answerGet('/admin/customers/:id/contacts', () =>
      page([contact({ name: 'Eli Fox', invitation_status: 'failed', invitation: unclear })]),
    )
    openSetup('/customers/c1')
    expect(await screen.findByText(/may have been sent already/)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Send again: Eli Fox' })).toBeVisible()
  })

  it('is reached from the setup home', async () => {
    answerGet('/admin/setup/status', () => setupStatus())
    openSetup()
    await userEvent.click(await screen.findByRole('link', { name: /^Invitations/ }))
    await heading('Invitations')
  })
})
