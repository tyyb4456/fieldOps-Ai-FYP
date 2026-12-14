import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { timeOff, timeOffPage } from '@/test/admin-setup'
import { heading } from '@/test/customer'
import { dialog, fill, isClosed, press, send } from '@/test/dialog'
import { answerDelete, answerGet, answerPost, refusal } from '@/test/server'
import { openAsTechnician } from '@/test/technician'

vi.mock('@clerk/react', () => import('@/test/clerk'))

async function show() {
  openAsTechnician('/technician/profile')
  await heading('Profile')
}

it('shows the own time off on the own clock', async () => {
  answerGet('/technician/time-off', () =>
    timeOffPage([timeOff(), timeOff({ id: 'o2', source: 'admin' })], 'Europe/Istanbul'),
  )
  await show()
  const list = within(await screen.findByRole('list', { name: 'My time off' }))
  expect(list.getAllByText('20 Dec 2026, 22:00 – 22 Dec 2026, 22:00')).toHaveLength(2)
  expect(list.getByText('Holiday or leave · Added by an admin')).toBeVisible()
  expect(screen.getByText('Times are on the clock of Europe/Istanbul.')).toBeVisible()
})

it('adds one day, and cancels it', async () => {
  let entries: ReturnType<typeof timeOff>[] = []
  answerGet('/technician/time-off', () => timeOffPage(entries))
  const added = answerPost('/technician/time-off', () => {
    entries = [timeOff({ starts_at: '2026-12-20T19:00:00Z', ends_at: '2026-12-21T19:00:00Z' })]
    return Response.json(entries[0], { status: 201 })
  })
  const cancelled = answerDelete('/technician/time-off/:id')
  await show()
  expect(await screen.findByText('There is no time off.')).toBeVisible()
  await press('Add time off')
  await fill('First day', '2026-12-21')
  await send('Add')
  await isClosed()
  expect(added[0]!.key).toBeTruthy()
  expect(added[0]!.body).toMatchObject({
    starts_at: '2026-12-20T19:00:00.000Z',
    ends_at: '2026-12-21T19:00:00.000Z',
  })

  await userEvent.click(await screen.findByRole('button', { name: 'Cancel 21 Dec 2026' }))
  await send('Cancel time off')
  await isClosed()
  expect(cancelled).toEqual(['/api/v1/technician/time-off/o1'])
})

it('a refusal stays in the form with what was typed', async () => {
  answerGet('/technician/time-off', () => timeOffPage([]))
  answerPost('/technician/time-off', () =>
    refusal(422, 'VALIDATION_ERROR', {
      fields: [{ field: 'ends_at', problem: 'This is in the past.' }],
    }),
  )
  await show()
  await userEvent.click(await screen.findByRole('button', { name: 'Add time off' }))
  await fill('First day', '2020-01-01')
  await fill(/Note/, 'Too late')
  await send('Add')
  expect(await dialog().findByText('This is in the past.')).toBeVisible()
  expect(dialog().getByLabelText(/Note/)).toHaveValue('Too late')
})

it('after an error, nothing can be added before the clock is known', async () => {
  answerGet('/technician/time-off', () => refusal(403, 'FORBIDDEN'))
  await show()
  expect(await screen.findByRole('alert')).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Add time off' })).not.toBeInTheDocument()
})
