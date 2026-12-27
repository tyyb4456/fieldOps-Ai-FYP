import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Me, Role } from '@/features/identity/use-me'
import '@/test/areas'
import { emptyAdmin } from '@/test/admin'
import { emptyLists, openAs } from '@/test/customer'
import { answerGet, answerPut, refusal } from '@/test/server'
import { emptyTechnician } from '@/test/technician'

vi.mock('@clerk/react', () => import('@/test/clerk'))

beforeEach(() => {
  emptyAdmin()
  emptyTechnician()
  emptyLists()
})

const emails = () => screen.findByRole('switch', { name: 'Send me emails' })

/** The answers follow the switch, like the backend. */
function open(role: Role) {
  let enabled = true
  openAs(`/${role}/profile`, { roles: [role] })
  const me: Me = {
    user: {
      id: 'u1',
      display_name: 'Sam Lee',
      email: 'sam@example.test',
      emails_enabled: true,
    },
    organizations: [{ id: 'org', name: 'Acme Service', roles: [role] }],
    active_organization_id: 'org',
    roles: [role],
    permissions: [],
    customer_accounts: [],
    technician_profile_id: null,
    chat_areas: [],
  }
  answerGet('/me', () => Response.json({ ...me, user: { ...me.user, emails_enabled: enabled } }))
  return answerPut('/me/email-notifications', ({ body }) => {
    enabled = (body as { enabled: boolean }).enabled
    return Response.json({ enabled })
  })
}

it.each(['customer', 'technician', 'admin'] as const)(
  'the %s switches emails off and on',
  async (role) => {
    const saved = open(role)
    expect(await emails()).toBeChecked()
    expect(await emails()).toHaveAccessibleDescription(/The list in the app always has everything/)

    await userEvent.click(await emails())
    await waitFor(async () => expect(await emails()).not.toBeChecked())
    await waitFor(() => expect(saved).toHaveLength(1))
    // A click while the first one is being saved does nothing, so wait for it.
    await waitFor(async () => {
      if (saved.length < 2) await userEvent.click(await emails())
      expect(saved).toHaveLength(2)
    })

    expect(saved.map(({ body }) => body)).toEqual([{ enabled: false }, { enabled: true }])
    await waitFor(async () => expect(await emails()).toBeChecked())
  },
)

it('goes back when it was not saved, and says so', async () => {
  open('customer')
  answerPut('/me/email-notifications', () => refusal(500, 'INTERNAL_ERROR'))

  await userEvent.click(await emails())

  expect(await screen.findByRole('alert')).toHaveTextContent('problem on our side')
  expect(await emails()).toBeChecked()
})
