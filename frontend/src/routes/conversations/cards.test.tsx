import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Conversation, Message } from '@/features/conversations/queries'
import type { Question } from '@/features/questions/use-answer'
import {
  chatPath,
  FakeChat,
  message,
  questionCard,
  reply,
  statusCard,
  type FakeCard,
} from '@/test/chat'
import { openAs } from '@/test/customer'
import { dialog, field, fill, isClosed, press, send } from '@/test/dialog'
import { setWide } from '@/test/screen'
import { answerPost, refusal } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

let chat: FakeChat

const ABOUT = {
  customer: {
    area: 'customer',
    scope: 'complaint',
    title: 'Complaint FO-7',
    linked_complaint_id: 'c1',
    linked_complaint_reference: 'FO-7',
  },
  technician: {
    area: 'technician',
    scope: 'work_order',
    title: 'Job WO-3',
    linked_work_order_id: 'w1',
    linked_work_order_reference: 'WO-3',
  },
  admin: {
    area: 'admin',
    scope: 'complaint',
    title: 'Complaint FO-7',
    linked_complaint_id: 'c1',
    linked_complaint_reference: 'FO-7',
  },
} as const

async function show(
  area: keyof typeof ABOUT,
  cards: FakeCard[] = [],
  change: Partial<Conversation> = {},
  before: Message[] = [],
) {
  chat = new FakeChat({ ...ABOUT[area], ...change }, before)
  for (const card of cards) chat.post(card)
  openAs(chatPath(area), {
    roles: [area],
    chat: true,
    ...(area === 'customer' ? {} : { accounts: [] }),
  })
  await screen.findByRole('region', { name: 'Messages' })
}

const log = () => within(screen.getByRole('region', { name: 'Messages' }))
const card = (name: string) => log().findByRole('group', { name })
const buttons = (name: string) =>
  within(screen.getByRole('group', { name })).queryAllByRole('button')
const news = () => screen.getByRole('status', { name: 'New cards in this chat' })
const onServer = (change: () => void) => act(async () => change())
/** The open chat looks for news by itself. */
const LOOK = { timeout: 15_000 }

const answers = (respond: () => Response) =>
  answerPost('/information-requests/:id/responses', respond)
const accepted = () => Response.json({ id: 'q1', response_id: 'r1', status: 'answered' })

describe('a question', () => {
  it('is answered in the chat, and then shows the answer without a button', async () => {
    await show('customer', [questionCard()])
    const sent = answers(() => {
      chat.change('q1', { status: 'answered' }, [
        { key: 'details', label: 'Your answer', value: 'Room 204.' },
      ])
      return accepted()
    })
    expect(await card('We have a question')).toHaveTextContent('Which room?')
    expect(await card('We have a question')).toHaveClass('bg-attention')

    await press('Answer')
    await fill('Your answer', 'Room 204.')
    await send('Send answer')

    await isClosed()
    expect(await log().findByText('Room 204.')).toBeInTheDocument()
    expect(buttons('We have a question')).toHaveLength(0)
    expect(await card('We have a question')).not.toHaveClass('bg-attention')
    expect(log().getByText(/Answered by Farah/)).toBeInTheDocument()
    expect(sent.map(({ body }) => body)).toEqual([
      { answers: { details: 'Room 204.' }, evidence_ids: [] },
    ])
    expect(sent[0]!.key).toBeTruthy()
    expect(screen.getByRole('region', { name: 'Complaint FO-7' })).toHaveFocus()
  })

  it('keeps the typed text when somebody else was faster', async () => {
    await show('customer', [questionCard()])
    answers(() => {
      chat.change('q1', { status: 'answered' }, [
        { key: 'details', label: 'Your answer', value: 'From a colleague.' },
      ])
      return refusal(409, 'INFORMATION_REQUEST_NOT_OPEN', {}, 'It was answered already.')
    })
    await card('We have a question')
    await press('Answer')
    await fill('Your answer', 'Mine')
    await send('Send answer')

    expect(await dialog().findByRole('alert')).toHaveTextContent('It was answered already.')
    expect(await dialog().findByText(/This is not possible any more/)).toBeInTheDocument()
    expect(field('Your answer')).toHaveValue('Mine')
    await userEvent.click(dialog().getByRole('button', { name: 'Close' }))
    expect(await log().findByText('From a colleague.')).toBeInTheDocument()
    expect(buttons('We have a question')).toHaveLength(0)
  })

  it('keeps the typed text when a tablet is turned', async () => {
    await show('customer', [questionCard()])
    await card('We have a question')
    await press('Answer')
    await fill('Your answer', 'Half a thought')

    act(() => setWide(true))

    // Now with the list beside it.
    expect(await screen.findByRole('list', { name: 'Your chats', hidden: true })).toBeVisible()
    expect(field('Your answer')).toHaveValue('Half a thought')
  })

  it('can be sent again after an error', async () => {
    await show('customer', [questionCard()])
    let isDown = true
    answers(() => (isDown ? refusal(422, 'VALIDATION_ERROR', {}, 'Not like this.') : accepted()))
    await card('We have a question')
    await press('Answer')
    await fill('Your answer', 'Mine')
    await send('Send answer')
    expect(await dialog().findByRole('alert')).toHaveTextContent('Not like this.')
    expect(field('Your answer')).toHaveValue('Mine')
    isDown = false

    await send('Send answer')

    await isClosed()
  })

  it('shows by itself that a colleague has answered', async () => {
    await show('customer', [questionCard()])
    await card('We have a question')

    await onServer(() =>
      chat.change('q1', { status: 'answered' }, [
        { key: 'details', label: 'Your answer', value: 'From a colleague.' },
      ]),
    )

    expect(await log().findByText('From a colleague.', {}, LOOK)).toBeInTheDocument()
    expect(buttons('We have a question')).toHaveLength(0)
  }, 20_000)

  it.each([
    ['cancelled', 'This question was withdrawn. Nothing is left to do.'],
    ['expired', 'This was closed without an answer.'],
  ] as const)('says that it is over: %s', async (status, text) => {
    await show('customer', [questionCard({ status, allowed_actions: [] })])

    expect(await card('We have a question')).toHaveTextContent(text)
    expect(buttons('We have a question')).toHaveLength(0)
  })
})

describe('is it fixed', () => {
  const asked: Partial<Question> = {
    kind: 'resolution_confirmation',
    prompt: 'The work is finished. Is the problem fixed?',
    due_at: '2026-12-08T09:00:00Z',
  }

  it('takes a yes with one tap', async () => {
    await show('customer', [questionCard(asked, 'Is it fixed?')])
    const sent = answers(() => {
      chat.change('q1', { status: 'answered' }, [
        { key: 'outcome', label: 'Is it fixed?', value: 'fixed' },
      ])
      chat.post(statusCard({ title: 'The complaint is completed.', status: 'completed' }))
      return accepted()
    })
    expect(await card('Is it fixed?')).toHaveTextContent('we will close this on')

    await press('Yes, it’s fixed')

    expect(await card('The complaint is completed.')).toHaveTextContent('Now:Completed')
    expect(buttons('Is it fixed?')).toHaveLength(0)
    expect(await screen.findByText('Thank you. The complaint is completed.')).toBeInTheDocument()
    expect(sent.map(({ body }) => body)).toEqual([
      { answers: { outcome: 'fixed' }, evidence_ids: [] },
    ])
    expect(screen.getByRole('region', { name: 'Complaint FO-7' })).toHaveFocus()
  })

  it('asks what is wrong after a no', async () => {
    await show('customer', [questionCard(asked, 'Is it fixed?')])
    const sent = answers(accepted)
    await card('Is it fixed?')
    await press('No, still a problem')
    await send('Send')
    expect(sent).toHaveLength(0)
    await fill('What is still wrong?', 'It still leaks.')

    await send('Send')

    await isClosed()
    expect(sent.map(({ body }) => body)).toEqual([
      { answers: { outcome: 'not_fixed', comment: 'It still leaks.' }, evidence_ids: [] },
    ])
  })

  it('says why a yes was not possible any more', async () => {
    await show('customer', [questionCard(asked, 'Is it fixed?')])
    answers(() => {
      chat.change('q1', { status: 'expired' })
      return refusal(409, 'INFORMATION_REQUEST_NOT_OPEN', {}, 'It was closed already.')
    })
    await card('Is it fixed?')

    await press('Yes, it’s fixed')

    expect(await screen.findByText(/^It was closed already\./)).toBeInTheDocument()
    await waitFor(() => expect(buttons('Is it fixed?')).toHaveLength(0))
  })
})

describe('what happened', () => {
  it('shows the status of now only once, and links the complaint', async () => {
    await show('customer', [
      statusCard({ title: 'We accepted your complaint.', status: 'in_progress' }),
      statusCard({ title: 'The technician has started.', status: 'in_progress' }),
    ])

    expect(await card('We accepted your complaint.')).not.toHaveTextContent('Now:')
    const newest = await card('The technician has started.')
    expect(newest).toHaveTextContent('Now:In progress')
    expect(within(newest).getByRole('link', { name: 'Open the complaint' })).toHaveAttribute(
      'href',
      '/customer/complaints/c1',
    )
    expect(buttons('The technician has started.')).toHaveLength(0)
  })

  it('says why, and until when it can be reopened', async () => {
    await show('customer', [
      statusCard({
        title: 'We closed the complaint.',
        status: 'completed',
        summary: 'Nobody answered in time.',
        reopen_deadline: '2026-12-20T09:00:00Z',
      }),
    ])

    const done = await card('We closed the complaint.')
    expect(done).toHaveTextContent('Why: Nobody answered in time.')
    expect(done).toHaveTextContent('You can reopen it until')
  })

  it.each([
    ['pending', null, 'Our team decides.'],
    ['rejected', 'Nearly done.', 'Answer: Nearly done.'],
    ['approved', null, 'Our team has accepted the request.'],
  ] as const)('shows a request to cancel: %s', async (status, text, expected) => {
    await show('customer', [
      statusCard({
        entity: { type: 'approval_request', id: 'r1' },
        title: 'Request to cancel',
        status,
        summary: 'We moved out.',
        reply: text,
      }),
    ])

    expect(await card('Request to cancel')).toHaveTextContent('Reason: We moved out.')
    expect(await card('Request to cancel')).toHaveTextContent(expected)
  })

  it('brings a card that came to the open chat, and says it once', async () => {
    await show('customer', [], {}, [message()])
    await log().findByText('An old question.')
    expect(news()).toBeEmptyDOMElement()

    await onServer(() =>
      chat.post(statusCard({ title: 'We did not accept it.', summary: 'Not ours.' })),
    )

    await log().findByRole('group', { name: 'We did not accept it.' }, LOOK)
    expect(news()).toHaveTextContent('We did not accept it. Not ours.')
    expect(log().queryByRole('status')).toBeNull()
  }, 20_000)

  it('comes at once while an answer is being written, and does not disturb it', async () => {
    await show('customer')
    await userEvent.type(await screen.findByRole('textbox', { name: 'Your message' }), 'Hi')
    await userEvent.click(screen.getByRole('button', { name: /^Send/ }))
    await onServer(() => chat.say('One '))
    await log().findByText('One')

    await onServer(() => chat.post(statusCard({ title: 'A technician has the job.' })))

    await card('A technician has the job.')
    await onServer(() => {
      chat.say('two.')
      chat.end()
    })
    expect(await log().findByText('One two.')).toBeInTheDocument()
    expect(log().getAllByText('Hi')).toHaveLength(1)
    const texts = screen.getByRole('region', { name: 'Messages' }).textContent!
    expect(texts.indexOf('A technician has the job.')).toBeLessThan(texts.indexOf('One two.'))
  })

  it('loads no old card as news', async () => {
    const many = Array.from({ length: 30 }, (_, number) =>
      message({ message_id: `m${number}`, content: `Message ${number}.` }),
    )
    const old = message({
      type: 'card',
      message_id: 'old',
      card: statusCard({ title: 'Long ago' }),
    })
    await show('customer', [], {}, [old, ...many])
    await log().findByText('Message 29.')

    await press('Load earlier')

    await card('Long ago')
    expect(news()).toBeEmptyDOMElement()
  })
})

describe('a technician', () => {
  it('adds what is missing in the report', async () => {
    const missing = {
      kind: 'completion_details',
      work_order_id: 'w1',
      prompt: 'Please add it.',
    } as const
    await show('technician', [questionCard(missing, 'Something is missing in your report')])
    const sent = answers(accepted)
    await card('Something is missing in your report')

    await press('Add what is missing')
    await fill('Your answer', 'A new valve.')
    await send('Send answer')

    await isClosed()
    expect(sent).toHaveLength(1)
  })

  it('goes to the job to change a report', async () => {
    const back = {
      kind: 'report_correction',
      work_order_id: 'w1',
      prompt: 'Which line?',
    } as const
    await show('technician', [questionCard(back, 'Your report came back')])

    expect(
      within(await card('Your report came back')).getByRole('link', { name: 'Go to the report' }),
    ).toHaveAttribute('href', '/technician/jobs/w1')
  })

  it('sees only that there was a question after losing the job', async () => {
    const gone = { ...questionCard({}, 'Your report came back'), request: null }
    await show('technician', [gone], { allowed_actions: [] })

    expect(await card('Your report came back')).toHaveTextContent('the job is not yours now')
    expect(buttons('Your report came back')).toHaveLength(0)
    expect(screen.getByText(/You can read this chat, but not write/)).toBeInTheDocument()
  })
})

describe('what waits for an admin', () => {
  const pinned = (id: string, type: 'complaint_review' | 'assignment_review', kind = 'initial') =>
    ({
      card_type: type === 'assignment_review' ? type : 'approval_request',
      entity: { type: 'approval_request', id },
      review_type: type,
      review_kind: type === 'complaint_review' ? kind : null,
      version: 1,
      requested_at: '2026-12-01T09:00:00Z',
      reason: null,
    }) as Conversation['pinned_cards'][number]

  it('links the review, and decides nothing here', async () => {
    await show('admin', [], { pinned_cards: [pinned('r1', 'complaint_review')] })

    const waiting = within(screen.getByRole('region', { name: 'Waits for your decision' }))
    expect(waiting.getByRole('link', { name: /Check the complaint/ })).toHaveAttribute(
      'href',
      '/admin/reviews/r1',
    )
    expect(waiting.queryByRole('button')).toBeNull()
    expect(screen.getByRole('status', { name: 'New decisions in this chat' })).toBeEmptyDOMElement()
  })

  it('comes and goes with the work', async () => {
    await show('admin', [], { pinned_cards: [pinned('r1', 'complaint_review', 'reopen')] })
    expect(screen.getByRole('link', { name: /Check it again/ })).toBeInTheDocument()

    chat.now = { ...chat.now, pinned_cards: [pinned('r2', 'assignment_review')] }

    expect(await screen.findByRole('link', { name: /Choose a technician/ }, LOOK)).toBeVisible()
    expect(screen.queryByRole('link', { name: /Check it again/ })).toBeNull()
    expect(screen.getByRole('status', { name: 'New decisions in this chat' })).toHaveTextContent(
      'Waits for your decision: Choose a technician',
    )
  }, 20_000)
})

it('answers a card also when no new message can be sent', async () => {
  await show('customer', [questionCard()], {}, [message(), reply()])
  chat.refusals = [() => refusal(503, 'CHAT_UNAVAILABLE', {}, 'The chat is not available now.')]
  await userEvent.type(await screen.findByRole('textbox', { name: 'Your message' }), 'Hi')
  await userEvent.click(screen.getByRole('button', { name: /^Send/ }))
  expect(await screen.findByRole('alert')).toHaveTextContent('The chat is not available now.')
  const sent = answers(accepted)

  await press('Answer')
  await fill('Your answer', 'Room 204.')
  await send('Send answer')

  await isClosed()
  expect(sent).toHaveLength(1)
})
