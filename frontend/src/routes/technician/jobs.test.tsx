import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { JOB_ID } from '@/test/admin'
import { complaint, heading, openAs } from '@/test/customer'
import { answerGet, answerPost, page, refusal } from '@/test/server'
import { correction, emptyTechnician, listedJob, openAsTechnician } from '@/test/technician'

vi.mock('@clerk/react', () => import('@/test/clerk'))

beforeEach(emptyTechnician)

const parameters = (request: Request | undefined) =>
  Object.fromEntries(new URL(request!.url).searchParams)
const press = (name: string) => userEvent.click(screen.getByRole('button', { name }))

it('shows what waits, and the jobs with what matters on the way there', async () => {
  const asked = answerGet('/information-requests', () => page([correction()]))
  const listed = answerGet('/work-orders/assigned', () =>
    page([
      listedJob({
        status: 'assigned',
        allowed_actions: ['start'],
        complaint: complaint({ priority: 'urgent', severity: 'safety_risk' }),
      }),
      listedJob({
        work_order_id: 'w4',
        display_reference: 'WO-4',
        status: 'assigned',
        allowed_actions: ['start'],
        created_at: '2027-01-01T09:00:00Z',
      }),
    ]),
  )
  openAsTechnician('/technician')

  const waiting = within(await screen.findByRole('region', { name: 'Needs your attention' }))
  const link = await waiting.findByRole('link', { name: 'Your report came back · FO-7' })
  expect(link).toHaveAttribute('href', `/technician/jobs/${JOB_ID}`)
  expect(waiting.getByText('Which seal did you use?')).toBeInTheDocument()
  expect(await waiting.findByRole('link', { name: 'New job · WO-4' })).toBeInTheDocument()
  // The next one is big in the list, and not here too.
  expect(waiting.queryByRole('link', { name: 'New job · WO-3' })).not.toBeInTheDocument()
  // Only as the technician, also for a person who is a customer too.
  expect(parameters(asked[0])).toEqual({ status: 'open', addressee: 'technician' })

  const jobs = within(await screen.findByRole('list', { name: 'Jobs' }))
  expect(jobs.getByRole('link', { name: 'WO-3 · Water pump' })).toHaveAttribute(
    'href',
    `/technician/jobs/${JOB_ID}`,
  )
  const [card] = jobs.getAllByRole('listitem')
  expect(within(card!).getByRole('button', { name: 'Start the work' })).toBeInTheDocument()
  for (const text of ['New', 'Safety risk', 'Urgent priority', 'Green Hotel · Cellar']) {
    expect(card).toHaveTextContent(text)
  }
  expect(parameters(listed[0])).toEqual({ status: 'active' })
})

it('shows finished jobs, loads more, and keeps the filter in the address', async () => {
  const asked = answerGet('/work-orders/assigned', ({ url }) => {
    if (url.includes('active')) return page([])
    if (url.includes('cursor')) return page([listedJob({ work_order_id: 'w2' })])
    return page([listedJob({ status: 'completed' })], 'next')
  })
  openAsTechnician('/technician')
  expect(await screen.findByText('You have no open jobs')).toBeInTheDocument()
  expect(screen.getByText('Nothing waits for you.')).toBeInTheDocument()

  await press('Finished')
  await screen.findByRole('list', { name: 'Jobs' })
  await press('Load more')

  await waitFor(() => expect(screen.getAllByRole('link', { name: /^WO-3/ })).toHaveLength(2))
  expect(asked.map(parameters)).toEqual([
    { status: 'active' },
    { status: 'finished' },
    { status: 'finished', cursor: 'next' },
  ])
  expect(window.location.search).toBe('?state=finished')
})

it('one part that does not load does not hide the other', async () => {
  answerGet('/information-requests', () => refusal(403, 'PERMISSION_DENIED', {}, 'Not you.'))
  openAsTechnician('/technician?state=finished')

  expect(await screen.findByText('Not you.')).toBeInTheDocument()
  expect(await screen.findByText('You have no finished jobs')).toBeInTheDocument()
})

it('a customer gets none of it, and nothing is asked', async () => {
  const asked = answerGet('/work-orders/assigned', () => page([]))
  openAs(`/technician/jobs/${JOB_ID}`)

  await heading('This page is not for you')
  expect(asked).toHaveLength(0)
})

it('starts the next job from the list, and says so when the button is gone', async () => {
  let isStarted = false
  answerGet('/work-orders/assigned', () =>
    page([
      isStarted
        ? listedJob({ status: 'in_progress' })
        : listedJob({ status: 'assigned', allowed_actions: ['start'] }),
    ]),
  )
  const sent = answerPost('/work-orders/:id/start', () => {
    isStarted = true
    return Response.json({})
  })
  openAsTechnician('/technician')
  expect(await screen.findByText('Only your next job, below.')).toBeInTheDocument()

  await press('Start the work')

  expect(await screen.findByText('The work has started.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Start the work' })).not.toBeInTheDocument()
  expect(sent).toHaveLength(1)
  expect(sent[0]!.body).toEqual({ expected_version: listedJob().version })
})
