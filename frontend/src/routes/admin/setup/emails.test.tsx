import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { FailedEmail } from '@/features/admin/setup/queries'
import { openSetup, setupStatus, someSetup } from '@/test/admin-setup'
import { heading } from '@/test/customer'
import { dialog, isClosed, press, send } from '@/test/dialog'
import { answerGet, answerPost, page, refusal } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

const failed = (change: Partial<FailedEmail> = {}): FailedEmail => ({
  email_id: 'e1',
  type: 'job_assigned',
  recipient_name: 'Amir Raza',
  recipient_role: 'technician',
  complaint_id: 'c1',
  complaint_reference: 'FO-7',
  failed_at: '2026-12-01T10:00:00Z',
  problem: 'refused',
  ...change,
})

/** What the server has now. */
let emails: FailedEmail[]

beforeEach(() => {
  someSetup()
  emails = [failed(), failed({ email_id: 'e2', recipient_name: 'Kim Lee', problem: 'unclear' })]
  answerGet('/admin/emails/failed', () => page(emails))
})

const show = async (permissions?: Parameters<typeof openSetup>[1]) => {
  openSetup('/emails', permissions ?? ['setup:read', 'user:manage'])
  return within(await screen.findByRole('list', { name: 'Failed emails' }))
}

it('shows who did not get what, and why', async () => {
  const [first, second] = (await show()).getAllByRole('listitem')

  expect(first).toHaveTextContent('Amir Raza')
  expect(first).toHaveTextContent('You have a new job')
  expect(first).toHaveTextContent('The email service refused it.')
  expect(within(first!).getByRole('link', { name: 'FO-7' })).toHaveAttribute(
    'href',
    '/admin/complaints/c1',
  )
  expect(second).toHaveTextContent('it may have arrived')
})

it('sends one again after a question, and it leaves the list', async () => {
  const posted = answerPost('/admin/emails/:id/send-again', () => {
    emails = emails.slice(1)
    return Response.json({ email_id: 'e1' }, { status: 202 })
  })
  await show()
  await press('Send again: Amir Raza, FO-7')
  expect(dialog().getByText('Send the email to Amir Raza again?')).toBeVisible()
  expect(dialog().queryByText(/a second time/)).not.toBeInTheDocument()
  await send('Send again')

  await isClosed()
  expect(posted).toHaveLength(1)
  expect(posted[0]!.key).toBeTruthy()
  expect(await screen.findByText('We try to send the email to Amir Raza again.')).toBeVisible()
  expect(screen.getAllByRole('button', { name: /^Send again/ })).toHaveLength(1)
})

it('warns when the first one may have arrived', async () => {
  await show()
  await press('Send again: Kim Lee, FO-7')
  expect(dialog().getByText(/They may get it a second time/)).toBeVisible()
})

it('says it when another admin was faster', async () => {
  answerPost('/admin/emails/:id/send-again', () =>
    refusal(409, 'EMAIL_NOT_FAILED', {}, 'This email does not need to be sent again.'),
  )
  await show()
  await press('Send again: Amir Raza, FO-7')
  await send('Send again')
  expect(await dialog().findByText(/does not need to be sent again/)).toBeVisible()
})

it('has no button without the permission', async () => {
  await show(['setup:read'])
  expect(screen.queryByRole('button', { name: /^Send again/ })).not.toBeInTheDocument()
})

it('says when nothing failed', async () => {
  emails = []
  openSetup('/emails')
  expect(await screen.findByText('No failed emails')).toBeVisible()
})

it('is reached from the setup home, which warns', async () => {
  answerGet('/admin/setup/status', () =>
    setupStatus({
      issues: [
        { code: 'EMAIL_FAILED', severity: 'warning', count: 2, hint: 'Hint.', screen: 'emails' },
      ],
    }),
  )
  openSetup()
  expect(await screen.findByRole('link', { name: '2 emails could not be sent' })).toHaveAttribute(
    'href',
    '/admin/setup/emails',
  )
  await userEvent.click(screen.getByRole('link', { name: /^Failed emails/ }))
  await heading('Failed emails')
})
