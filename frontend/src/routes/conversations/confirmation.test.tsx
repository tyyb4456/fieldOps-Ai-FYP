import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Prepared } from '@/features/conversations/queries'
import { chatPath, CHAT_ID, confirmationCard, FakeChat, statusCard } from '@/test/chat'
import { openAs } from '@/test/customer'
import { answerPost, refusal } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

let chat: FakeChat

async function show(action: Partial<Prepared> | null = {}) {
  chat = new FakeChat({
    area: 'customer',
    scope: 'complaint',
    title: 'Complaint FO-7',
    linked_complaint_id: 'c1',
    linked_complaint_reference: 'FO-7',
  })
  chat.post(confirmationCard(action))
  openAs(chatPath('customer'), { roles: ['customer'], chat: true })
  return screen.findByRole('group', { name: 'Cancel complaint FO-7?' })
}

const card = () => screen.getByRole('group', { name: 'Cancel complaint FO-7?' })
const buttons = () => within(card()).queryAllByRole('button')
const press = (name: string) => userEvent.click(within(card()).getByRole('button', { name }))
const path = (button: 'confirm' | 'refuse') => `/conversations/${CHAT_ID}/actions/a1/${button}`
/** The backend does it, and its answer says what has happened. */
const answers = (button: 'confirm' | 'refuse', now: Partial<Prepared>) =>
  answerPost(path(button), () => Response.json(chat.decide({ allowed_actions: [], ...now })))
const LOOK = { timeout: 15_000 }

describe('a card that waits', () => {
  it('shows exactly what will be saved, and what the button does', async () => {
    const shown = await show()

    expect(shown).toHaveClass('bg-attention')
    expect(shown).toHaveTextContent('We will cancel the complaint at once')
    expect(shown).toHaveTextContent('This will be saved:')
    // Also the line break.
    expect(within(shown).getByRole('definition').textContent).toBe('Maine khud theek\nkar liya.')
    expect(within(shown).getByRole('definition')).toHaveClass('whitespace-pre-wrap')
    expect(shown).toHaveTextContent('Nothing happens until you decide.')
    expect(buttons().map((one) => one.textContent)).toEqual(['Yes, cancel it', 'No, keep it'])
  })

  it.each([
    ['cancellation_requested', 'cancel_complaint', ['Ask to cancel', 'No, keep it']],
    ['reopened', 'reopen_complaint', ['Open it again', 'No, leave it']],
    ['answered', 'answer_question', ['Send answer', 'Don’t send it']],
    ['completed', 'answer_question', ['Yes, it’s fixed', 'Don’t send it']],
  ] as const)('names the buttons after what they do: %s', async (effect, kind, names) => {
    await show({ effect, kind })
    expect(buttons().map((one) => one.textContent)).toEqual(names)
  })

  it('shows our question and the answer in words', async () => {
    const shown = await show({
      kind: 'answer_question',
      effect: 'reopened',
      question: 'Is the problem fixed?',
      lines: [
        { key: 'outcome', label: 'Is the problem fixed?', value: 'not_fixed' },
        { key: 'comment', label: 'What is still wrong?', value: 'Ab bhi leak.' },
      ],
    })
    expect(shown).toHaveTextContent('Our question: Is the problem fixed?')
    expect(shown).toHaveTextContent('Not fixed')
    expect(shown).toHaveTextContent('Ab bhi leak.')
  })

  it('has no buttons when the chat can only be read', async () => {
    const shown = await show({ allowed_actions: [] })
    expect(buttons()).toHaveLength(0)
    expect(shown).not.toHaveClass('bg-attention')
  })
})

describe('the buttons', () => {
  it('confirm with the version that the person has seen', async () => {
    await show()
    const sent = answers('confirm', { state: 'done' })

    await press('Yes, cancel it')

    await waitFor(() => expect(buttons()).toHaveLength(0))
    expect(card()).toHaveTextContent('You confirmed this. The complaint is cancelled.')
    expect(card()).toHaveTextContent('This was saved:')
    expect(card()).not.toHaveClass('bg-attention')
    expect(within(card()).getByRole('link', { name: 'Open the complaint' })).toHaveAttribute(
      'href',
      '/customer/complaints/c1',
    )
    expect(sent.map(({ body }) => body)).toEqual([{ expected_version: 3 }])
    expect(sent[0]!.key).toBeTruthy()
    // The button is gone, so the keyboard is in the chat.
    expect(screen.getByRole('region', { name: 'Complaint FO-7' })).toHaveFocus()
  })

  it('say no', async () => {
    await show()
    const sent = answers('refuse', { state: 'refused', effect: null })

    await press('No, keep it')

    await waitFor(() => expect(buttons()).toHaveLength(0))
    expect(card()).toHaveTextContent('You said no. The complaint was not cancelled.')
    expect(card()).toHaveTextContent('This was not saved:')
    expect(sent).toHaveLength(1)
  })

  it('say nothing is done before the server has answered', async () => {
    await show()
    let respond!: (response: Response) => void
    answerPost(path('confirm'), () => new Promise<Response>((resolve) => (respond = resolve)))

    await press('Yes, cancel it')

    expect(await within(card()).findByRole('button', { name: 'Sending…' })).toBeDisabled()
    expect(within(card()).getByRole('button', { name: 'No, keep it' })).toBeDisabled()
    expect(card()).not.toHaveTextContent('You confirmed this')
    await act(async () =>
      respond(Response.json(chat.decide({ state: 'done', allowed_actions: [] }))),
    )
    await waitFor(() => expect(buttons()).toHaveLength(0))
  })

  it('show the new state when the complaint has changed, and do nothing', async () => {
    await show()
    const sent = answerPost(path('confirm'), () => {
      chat.decide({ version: 4, effect: 'cancellation_requested' })
      return refusal(409, 'STALE_VERSION', { current_version: 4 })
    })

    await press('Yes, cancel it')

    expect(await within(card()).findByRole('alert')).toHaveTextContent('nothing was done yet')
    expect(await within(card()).findByRole('button', { name: 'Ask to cancel' })).toBeEnabled()
    expect(card()).toHaveTextContent('Work has started already, so our team decides.')
    await press('Ask to cancel')
    await waitFor(() => expect(sent).toHaveLength(2))
    expect(sent[1]!.body).toEqual({ expected_version: 4 })
    expect(sent[1]!.key).not.toBe(sent[0]!.key)
  })

  it('can be pressed again with the same key when the connection broke', async () => {
    await show()
    let isDown = true
    const sent = answerPost(path('confirm'), () =>
      isDown
        ? Response.error()
        : Response.json(chat.decide({ state: 'done', allowed_actions: [] })),
    )

    await press('Yes, cancel it')
    expect(await within(card()).findByRole('alert')).toHaveTextContent('could not be reached')
    isDown = false
    await press('Yes, cancel it')

    await waitFor(() => expect(buttons()).toHaveLength(0))
    expect(sent[1]!.key).toBe(sent[0]!.key)
  })
})

describe('how it can end', () => {
  it.each([
    [{ state: 'failed', error_code: 'COMPLAINT_STATE_CONFLICT' }, 'the complaint has changed'],
    [{ state: 'failed', error_code: 'REOPEN_WINDOW_CLOSED' }, 'too late to open it again'],
    [{ state: 'failed', error_code: 'SOMETHING_NEW' }, 'This did not work.'],
    [{ state: 'ended', end_reason: 'expired' }, 'nobody confirmed it in time'],
    [{ state: 'ended', end_reason: 'replaced' }, 'a newer one took its place'],
    [{ state: 'ended', end_reason: 'not_possible' }, 'not possible any more'],
  ] as const)('says why, and that nothing was changed: %o', async (how, text) => {
    const shown = await show({ effect: null, allowed_actions: [], ...how })
    expect(shown).toHaveTextContent(text)
    expect(shown).toHaveTextContent('Nothing was changed')
    expect(shown).toHaveTextContent('This was not saved:')
    expect(buttons()).toHaveLength(0)
    expect(shown).not.toHaveClass('bg-attention')
  })

  it('shows nothing of a complaint that is not theirs any more', async () => {
    const shown = await show(null)
    expect(shown).toHaveTextContent('You cannot see this complaint any more.')
    expect(buttons()).toHaveLength(0)
  })

  it('notices by itself what happened on another page', async () => {
    await show()
    act(
      () =>
        void chat.decide({
          state: 'ended',
          end_reason: 'not_possible',
          effect: null,
          allowed_actions: [],
        }),
    )
    await waitFor(() => expect(buttons()).toHaveLength(0), LOOK)
    expect(card()).toHaveTextContent('not possible any more')
  }, 20_000)
})

it('tells a screen reader about a new card', async () => {
  await show({ state: 'refused', effect: null, allowed_actions: [] })
  const news = screen.getByRole('status', { name: 'New cards in this chat' })
  expect(news).toBeEmptyDOMElement()
  act(() => chat.post(confirmationCard({ id: 'a2' }, 'Open complaint FO-7 again?')))
  await waitFor(
    () =>
      expect(news).toHaveTextContent(
        'Open complaint FO-7 again? It waits for you to confirm it or to say no.',
      ),
    LOOK,
  )
  act(() => chat.post(statusCard()))
  await waitFor(() => expect(news).toHaveTextContent('We accepted your complaint.'), LOOK)
}, 40_000)
