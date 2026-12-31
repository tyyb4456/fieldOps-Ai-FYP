import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Schemas } from '@/lib/api/client'
import { emptyAdmin, openAsAdmin, pending, review, REVIEW_ID } from '@/test/admin'
import { complaint } from '@/test/customer'
import { answerGet, answerPost, page } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

const NEXT = 'r-next'
let waiting: ReturnType<typeof pending>[]

/** Always after `/reviews/:id`, which fits its address too. */
const list = () => answerGet('/reviews/pending', () => page(waiting))

beforeEach(() => {
  emptyAdmin()
  waiting = [
    pending(),
    pending({ review_id: NEXT, complaint_reference: 'FO-8', description: 'It is too warm.' }),
  ]
  answerGet('/reviews/:id', ({ url }) =>
    Response.json(
      url.endsWith(NEXT)
        ? review({ review_id: NEXT, complaint: complaint({ display_reference: 'FO-8' }) })
        : review(),
    ),
  )
  list()
})

const part = async () => within(await screen.findByRole('region', { name: 'Decide next' }))

it('decides the first one without leaving the page, and goes on with the next one', async () => {
  const sent = answerPost('/reviews/:id/decision', () => {
    waiting = waiting.slice(1)
    return Response.json({ status: 'recorded', workflow_resume: 'scheduled' })
  })
  openAsAdmin('/admin')
  const next = await part()
  await userEvent.click(await next.findByRole('button', { name: 'Approve' }))
  const dialog = within(await screen.findByRole('dialog', { name: 'Approve FO-7?' }))

  await userEvent.click(dialog.getByRole('button', { name: 'Approve' }))

  expect(await screen.findByText(/^Approved\. The next step/)).toBeInTheDocument()
  expect(sent[0]!.body).toEqual({ decision: 'approve', comment: null, expected_version: 5 })
  await waitFor(() => expect(next.queryByText('Water is leaking.')).not.toBeInTheDocument())
  expect(next.getByRole('link', { name: 'FO-8 · Check the complaint' })).toBeInTheDocument()
  expect(window.location.pathname).toBe('/admin')
})

it('keeps what was typed when somebody else was faster', async () => {
  openAsAdmin('/admin')
  await userEvent.click(await (await part()).findByRole('button', { name: 'Reject' }))
  const dialog = within(await screen.findByRole('dialog'))
  await userEvent.type(dialog.getByRole('textbox'), 'Not ours.')

  // The list asks again by itself. Here the person sends it, and the answer says so.
  waiting = waiting.slice(1)
  answerGet('/reviews/:id', () =>
    Response.json(review({ status: 'approved', allowed_actions: [] as Schemas['Decision'][] })),
  )
  list()
  answerPost('/reviews/:id/decision', () =>
    Response.json(
      { error: { code: 'REVIEW_NOT_PENDING', message: 'Already decided.' } },
      { status: 409 },
    ),
  )
  await userEvent.click(dialog.getByRole('button', { name: 'Reject' }))

  // Behind the dialog the next one is there already.
  expect(await screen.findByRole('link', { name: /^FO-8/, hidden: true })).toBeInTheDocument()
  await waitFor(() => expect(screen.queryByText('Water is leaking.')).not.toBeInTheDocument())
  expect(screen.getByRole('textbox')).toHaveValue('Not ours.')
})

it.each(['assignment_review', 'report_review', 'cancellation_request'] as const)(
  'a %s has to be opened first',
  async (type) => {
    waiting = [pending({ type })]
    answerGet('/reviews/:id', () => Response.json(review({ type })))
    list()
    openAsAdmin('/admin')
    const next = await part()

    expect(await next.findByRole('link', { name: 'Open it to decide' })).toHaveAttribute(
      'href',
      `/admin/reviews/${REVIEW_ID}`,
    )
    expect(next.queryByRole('button')).not.toBeInTheDocument()
  },
)
