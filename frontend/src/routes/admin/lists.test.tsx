import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { emptyAdmin, openAsAdmin, pending, REVIEW_ID, summary } from '@/test/admin'
import { heading, ID, listed, openAs } from '@/test/customer'
import { setWide } from '@/test/screen'
import { answerGet, page, refusal } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

beforeEach(emptyAdmin)

const parameters = (request: Request | undefined) =>
  Object.fromEntries(new URL(request!.url).searchParams)
const region = async (name: string) => within(await screen.findByRole('region', { name }))
const select = (name: string) => screen.getByRole('combobox', { name })

describe('overview', () => {
  it('shows what waits, what to decide next, and the numbers', async () => {
    answerGet('/admin/operations/summary', () => Response.json(summary()))
    const reviews = answerGet('/reviews/pending', () => page([pending()]))
    openAsAdmin('/admin')

    const waiting = await region('Needs your attention')
    const toCheck = await waiting.findByRole('link', { name: '2 Complaints to check' })
    expect(toCheck).toHaveAttribute('href', '/admin/reviews?type=complaint')
    expect(toCheck).toHaveClass('bg-attention')
    // Amber only where something waits.
    expect(waiting.getByRole('link', { name: '0 Technicians to choose' })).not.toHaveClass(
      'bg-attention',
    )
    const next = await region('Decide next')
    expect(await next.findByRole('link', { name: 'FO-7 · Check the complaint' })).toHaveAttribute(
      'href',
      `/admin/reviews/${REVIEW_ID}`,
    )
    expect(parameters(reviews[0])).toEqual({ limit: '5' })
    const numbers = await region('Complaints')
    expect(numbers.getByText(/with a safety risk/)).toHaveTextContent(
      '3 open, 1 of them with a safety risk',
    )
    expect(numbers.getByRole('link', { name: 'Completed 4' })).toHaveAttribute(
      'href',
      '/admin/complaints?state=all&status=completed',
    )
    expect(numbers.queryByRole('link', { name: /In progress/ })).not.toBeInTheDocument()
  })

  it('leaves out reviews that this person does not decide', async () => {
    answerGet('/admin/operations/summary', () =>
      Response.json(summary({ pending_reviews: { report_review: 0 } })),
    )
    openAsAdmin('/admin')

    const waiting = await region('Needs your attention')
    await waiting.findByRole('link', { name: '0 Reports to check' })
    expect(waiting.getAllByRole('link')).toHaveLength(1)
    expect(await screen.findByText('Nothing waits for a decision.')).toBeInTheDocument()
  })

  it('one part that does not load does not hide the other', async () => {
    answerGet('/admin/operations/summary', () => refusal(403, 'PERMISSION_DENIED', {}, 'Not you.'))
    answerGet('/reviews/pending', () => page([pending()]))
    openAsAdmin('/admin')

    expect(await screen.findAllByText('Not you.')).toHaveLength(2)
    expect(await screen.findByRole('link', { name: /^FO-7/ })).toBeInTheDocument()
  })
})

describe('reviews', () => {
  const two = () =>
    page(
      [
        pending({ severity: 'safety_risk', priority: 'urgent' }),
        pending({ review_id: 'r2', type: 'complaint_review', kind: 'reopen' }),
      ],
      'next',
    )

  it('are cards on a phone', async () => {
    answerGet('/reviews/pending', two)
    openAsAdmin('/admin/reviews')

    const cards = within(await screen.findByRole('list', { name: 'Reviews' }))
    const [first, second] = cards.getAllByRole('listitem')
    expect(first).toHaveTextContent('Safety risk')
    expect(first).toHaveTextContent('Urgent priority')
    expect(second).toHaveTextContent('FO-7 · Check it again')
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('are a table on a large screen', async () => {
    setWide(true)
    answerGet('/reviews/pending', two)
    openAsAdmin('/admin/reviews')

    const table = within(await screen.findByRole('table', { name: 'Reviews' }))
    expect(table.getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual([
      'Decision',
      'Problem',
      'Customer',
      'How bad',
      'Priority',
      'Waiting since',
    ])
    expect(table.getAllByRole('rowheader')[0]).toHaveTextContent('FO-7 · Check the complaint')
    expect(screen.queryByRole('list', { name: 'Reviews' })).not.toBeInTheDocument()
  })

  it('can be limited to one type, and load more', async () => {
    const asked = answerGet('/reviews/pending', ({ url }) =>
      url.includes('cursor') ? page([pending({ review_id: 'r3' })]) : two(),
    )
    openAsAdmin('/admin/reviews?type=report')
    await screen.findByRole('list', { name: 'Reviews' })
    expect(select('Show')).toHaveDisplayValue('Reports to check')
    await userEvent.click(screen.getByRole('button', { name: 'Load more' }))

    await waitFor(() => expect(screen.getAllByRole('link', { name: /^FO-7/ })).toHaveLength(3))
    expect(asked.map(parameters)).toEqual([{ type: 'report' }, { type: 'report', cursor: 'next' }])

    await userEvent.selectOptions(select('Show'), 'Requests to cancel')
    await waitFor(() => expect(parameters(asked.at(-1))).toEqual({ type: 'cancellation_request' }))
    expect(window.location.search).toBe('?type=cancellation_request')
  })

  it('says when nothing waits', async () => {
    openAsAdmin('/admin/reviews')
    expect(await screen.findByText('Nothing waits for a decision')).toBeInTheDocument()
  })
})

describe('complaints', () => {
  it('has filters that fit together and are kept in the address', async () => {
    const asked = answerGet('/complaints', () =>
      page([listed({ priority: 'high', status: 'pending_report_review' })]),
    )
    openAsAdmin('/admin/complaints')
    expect(await screen.findByRole('link', { name: 'FO-7' })).toHaveAttribute(
      'href',
      `/admin/complaints/${ID}`,
    )
    expect(screen.getByText('Report to check', { selector: 'span' })).toBeInTheDocument()
    expect(screen.getByText('High priority')).toBeInTheDocument()
    // Not only their own, unlike a customer.
    expect(parameters(asked[0])).toEqual({ state: 'open' })

    await userEvent.selectOptions(select('Status'), 'In progress')
    await userEvent.selectOptions(select('Priority'), 'Urgent')
    await userEvent.type(screen.getByRole('searchbox'), 'pump')
    await waitFor(() =>
      expect(parameters(asked.at(-1))).toEqual({
        state: 'open',
        status: 'in_progress',
        priority: 'urgent',
        q: 'pump',
      }),
    )

    // "In progress" is never finished, so it is dropped.
    await userEvent.selectOptions(select('Show'), 'Finished')
    await waitFor(() =>
      expect(parameters(asked.at(-1))).toEqual({
        state: 'finished',
        priority: 'urgent',
        q: 'pump',
      }),
    )
    expect(within(select('Status')).getAllByRole('option')).toHaveLength(4)
    expect(window.location.search).toBe('?priority=urgent&q=pump&state=finished')
  })

  it('is a table on a large screen', async () => {
    setWide(true)
    answerGet('/complaints', () => page([listed({ priority: 'normal' })]))
    openAsAdmin('/admin/complaints')

    const table = within(await screen.findByRole('table', { name: 'Complaints' }))
    expect(table.getByRole('rowheader')).toHaveTextContent('FO-7')
    expect(table.getByText('To check')).toBeInTheDocument()
  })

  it('says when the filters find nothing', async () => {
    openAsAdmin('/admin/complaints?priority=low&status=nonsense')
    expect(await screen.findByText('Nothing was found')).toBeInTheDocument()
    expect(select('Status')).toHaveDisplayValue('All')
  })
})

it('a customer gets none of it, and nothing is asked', async () => {
  const asked = answerGet('/admin/operations/summary', () => Response.json(summary()))
  openAs('/admin')

  await heading('This page is not for you')
  expect(asked).toHaveLength(0)
})
