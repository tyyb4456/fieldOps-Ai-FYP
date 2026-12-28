import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { setSession } from '@/test/clerk'
import { complaint, emptyLists, heading, ID, listed, openAs, question } from '@/test/customer'
import { answerGet, page, refusal } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

beforeEach(emptyLists)

const parameters = (request: Request | undefined) =>
  Object.fromEntries(new URL(request!.url).searchParams)
const region = (name: string) => screen.findByRole('region', { name })

describe('home', () => {
  it('shows what waits for the person, and the newest complaints', async () => {
    const questions = answerGet('/information-requests', () =>
      page([
        question(),
        question({
          id: 'q2',
          complaint_reference: 'FO-8',
          kind: 'resolution_confirmation',
          due_at: '2026-12-20T09:00:00Z',
        }),
      ]),
    )
    const complaints = answerGet('/complaints', () => page([listed()]))
    openAs('/customer')

    const waiting = within(await region('Needs your attention'))
    expect(await waiting.findByText('Which floor is it on?')).toBeInTheDocument()
    expect(waiting.getByText('We have a question · FO-7')).toHaveAttribute(
      'href',
      `/customer/complaints/${ID}`,
    )
    expect(waiting.getByText('Is it fixed? · FO-8')).toBeInTheDocument()
    expect(waiting.getByText(/Please answer by/)).toHaveTextContent('20 Dec 2026')
    const recent = within(await region('Recent complaints'))
    expect(await recent.findByRole('link', { name: 'FO-7' })).toBeInTheDocument()
    expect(recent.getByText('Being checked')).toBeInTheDocument()

    expect(parameters(questions[0])).toEqual({ status: 'open', addressee: 'customer' })
    expect(parameters(complaints[0])).toEqual({ mine: 'true', limit: '5' })
  })

  it('says that the details of an old complaint were deleted', async () => {
    answerGet('/complaints', () =>
      page([listed({ description: '', content_deleted_at: '2029-01-03T09:00:00Z' })]),
    )
    openAs('/customer')

    const recent = within(await region('Recent complaints'))
    expect(await recent.findByText('The details were deleted.')).toBeInTheDocument()
    expect(recent.getByRole('link', { name: 'FO-7' })).toBeInTheDocument()
  })

  it('says when there is nothing, and how to begin', async () => {
    openAs('/customer')

    expect(await screen.findByText('Nothing waits for you.')).toBeInTheDocument()
    expect(await screen.findByText('No complaints yet')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('link', { name: 'Report a problem' }))
    await heading('Report a problem')
  })

  it('one part that does not load does not hide the other', async () => {
    answerGet('/information-requests', () => refusal(403, 'PERMISSION_DENIED', {}, 'Not for you.'))
    answerGet('/complaints', () => page([listed()]))
    openAs('/customer')

    expect(await screen.findByRole('alert')).toHaveTextContent('Not for you.')
    expect(await screen.findByRole('link', { name: 'FO-7' })).toBeInTheDocument()
  })
})

describe('the list of complaints', () => {
  it('shows the open ones first, then the finished ones, and keeps that in the address', async () => {
    const asked = answerGet('/complaints', (request) =>
      page(
        parameters(request).state === 'finished'
          ? [listed({ display_reference: 'FO-1', status: 'completed' })]
          : [listed()],
      ),
    )
    openAs('/customer/complaints')
    await screen.findByRole('link', { name: 'FO-7' })
    expect(screen.getByRole('button', { name: 'Open' })).toHaveAttribute('aria-pressed', 'true')

    await userEvent.click(screen.getByRole('button', { name: 'Finished' }))

    expect(await screen.findByRole('link', { name: 'FO-1' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'FO-7' })).not.toBeInTheDocument()
    expect(window.location.search).toBe('?state=finished')
    expect(asked.map(parameters)).toEqual([
      { mine: 'true', state: 'open' },
      { mine: 'true', state: 'finished' },
    ])
  })

  it('searches once after typing, and says when nothing fits', async () => {
    const asked = answerGet('/complaints', (request) =>
      page(parameters(request).q ? [] : [listed()]),
    )
    openAs('/customer/complaints')
    await screen.findByRole('link', { name: 'FO-7' })

    await userEvent.type(screen.getByRole('searchbox'), 'boiler ')

    expect(await screen.findByText('Nothing was found')).toBeInTheDocument()
    expect(screen.getByText(/No open complaint fits “boiler”/)).toBeInTheDocument()
    expect(asked.map((request) => parameters(request).q)).toEqual([undefined, 'boiler'])
  })

  it('keeps a filter that was chosen right after typing', async () => {
    const asked = answerGet('/complaints', () => page([listed()]))
    openAs('/customer/complaints')
    await screen.findByRole('link', { name: 'FO-7' })

    await userEvent.type(screen.getByRole('searchbox'), 'boiler')
    // Before the search starts, which waits for a pause in typing.
    await userEvent.click(screen.getByRole('button', { name: 'Finished' }))

    await waitFor(() =>
      expect(parameters(asked.at(-1)!)).toEqual({ mine: 'true', state: 'finished', q: 'boiler' }),
    )
    expect(window.location.search).toBe('?state=finished&q=boiler')
  })

  it('loads more with the cursor', async () => {
    const asked = answerGet('/complaints', (request) =>
      parameters(request).cursor === 'next'
        ? page([listed({ complaint_id: 'c9', display_reference: 'FO-1' })])
        : page([listed()], 'next'),
    )
    openAs('/customer/complaints')

    await userEvent.click(await screen.findByRole('button', { name: 'Load more' }))

    expect(await screen.findByRole('link', { name: 'FO-1' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'FO-7' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument()
    // The button is gone, and the keyboard goes on from there.
    expect(screen.getByText('This is the end of the list.')).toHaveFocus()
    expect(asked).toHaveLength(2)
  })

  it('explains an error and tries again', async () => {
    let works = false
    answerGet('/complaints', () =>
      works ? page([listed()]) : refusal(403, 'PERMISSION_DENIED', {}, 'Not for you.'),
    )
    openAs('/customer/complaints')
    expect(await screen.findByRole('alert')).toHaveTextContent('Not for you.')

    works = true
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))

    expect(await screen.findByRole('link', { name: 'FO-7' })).toBeInTheDocument()
  })
})

it('nothing of one person is shown to the next one', async () => {
  answerGet('/complaints', () => page([listed({ description: 'A secret of Sam.' })]))
  answerGet('/complaints/:id', () => Response.json(complaint()))
  const { unmount } = openAs('/customer')
  await screen.findByText('A secret of Sam.')
  await userEvent.click(screen.getByRole('button', { name: 'Sign out' }))
  await screen.findByText('Clerk sign-in form')
  expect(screen.queryByText('A secret of Sam.')).not.toBeInTheDocument()

  // The next person signs in without loading the page again, and the server does not answer yet.
  answerGet('/complaints', () => new Promise<Response>(() => {}))
  window.history.pushState(null, '', '/customer')
  setSession({ userId: 'user_2' })
  window.dispatchEvent(new PopStateEvent('popstate'))

  await heading('Home')
  await waitFor(() => expect(screen.getByText('Nothing waits for you.')).toBeInTheDocument())
  expect(screen.queryByText('A secret of Sam.')).not.toBeInTheDocument()
  unmount()
})
