import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Prepared } from '@/features/conversations/queries'
import { chatPath, CHAT_ID, decisionCard, FakeChat } from '@/test/chat'
import { openAs } from '@/test/customer'
import { answerPost, refusal } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

let chat: FakeChat
const TITLE = 'Reject complaint FO-7?'

async function show(action: Partial<Prepared> = {}, title = TITLE) {
  chat = new FakeChat({
    area: 'admin',
    scope: 'complaint',
    title: 'Complaint FO-7',
    linked_complaint_id: 'c1',
    linked_complaint_reference: 'FO-7',
  })
  chat.post(decisionCard(action, title))
  openAs(chatPath('admin'), { roles: ['admin'], accounts: [], chat: true })
  return screen.findByRole('group', { name: title })
}

const card = () => screen.getByRole('group', { name: TITLE })
const buttons = () => within(card()).queryAllByRole('button')
const press = (name: string) => userEvent.click(within(card()).getByRole('button', { name }))
const path = (button: 'confirm' | 'refuse') => `/conversations/${CHAT_ID}/actions/d1/${button}`
const answers = (button: 'confirm' | 'refuse', now: Partial<Prepared>) =>
  answerPost(path(button), () => Response.json(chat.decide({ allowed_actions: [], ...now })))

describe('a decision that waits for the admin', () => {
  it('shows the comment whole, what the click does, and that only the button decides', async () => {
    const shown = await show()

    expect(shown).toHaveClass('bg-attention')
    expect(shown).toHaveTextContent('The complaint is rejected. The customer reads the reason.')
    expect(shown).toHaveTextContent('This will be saved with the decision:')
    expect(within(shown).getByRole('definition').textContent).toBe(
      'Ye warranty mein nahi hai.\nSorry.',
    )
    expect(shown).toHaveTextContent('A written “yes” decides nothing.')
    expect(buttons().map((one) => one.textContent)).toEqual(['Reject', 'Not now'])
    expect(within(shown).getByRole('link', { name: 'Open the review' })).toHaveAttribute(
      'href',
      '/admin/reviews/r1',
    )
  })

  it.each([
    [{ type: 'complaint_review', kind: 'reopen', decision: 'approved' }, 'Approve reopening'],
    [
      { type: 'report_review', kind: null, decision: 'changes_requested' },
      'Send back to technician',
    ],
    [{ type: 'cancellation_request', kind: null, decision: 'rejected' }, 'Refuse to cancel'],
  ] as const)('names the button after the decision: %o', async (review, button) => {
    await show({ review: { id: 'r1', ...review } })
    expect(buttons()[0]).toHaveTextContent(button)
  })

  it('has no comment when the admin gave none', async () => {
    const shown = await show({
      effect: 'approved',
      lines: [],
      review: { id: 'r1', type: 'complaint_review', kind: 'initial', decision: 'approved' },
    })
    expect(shown).not.toHaveTextContent('This will be saved')
  })
})

describe('the buttons', () => {
  it('confirm with the version of the review', async () => {
    await show()
    const sent = answers('confirm', { state: 'done' })

    await press('Reject')

    await waitFor(() => expect(buttons()).toHaveLength(0))
    expect(card()).toHaveTextContent('You confirmed this. The rejection is recorded')
    expect(sent.map(({ body }) => body)).toEqual([{ expected_version: 1 }])
  })

  it('say no', async () => {
    await show()
    answers('refuse', { state: 'refused', effect: null })

    await press('Not now')

    await waitFor(() => expect(buttons()).toHaveLength(0))
    expect(card()).toHaveTextContent('You said no. Nothing was decided.')
  })

  it('say why a card that was decided elsewhere did nothing', async () => {
    await show()
    answers('confirm', { state: 'failed', effect: null, error_code: 'REVIEW_NOT_PENDING' })

    await press('Reject')

    await waitFor(() => expect(buttons()).toHaveLength(0))
    expect(card()).toHaveTextContent('This was decided already')
    expect(card()).toHaveTextContent('Nothing was decided by this card.')
  })

  it('say what an old version means, and keep the card', async () => {
    await show()
    answerPost(path('confirm'), () => refusal(409, 'STALE_VERSION'))

    await press('Reject')

    expect(await within(card()).findByRole('alert')).toHaveTextContent(
      'The review has changed, so nothing was decided.',
    )
    expect(buttons()).toHaveLength(2)
  })
})

describe('a card that has ended', () => {
  it('says that the review was decided on its page or in another chat', async () => {
    const shown = await show({
      state: 'ended',
      end_reason: 'decided_elsewhere',
      effect: null,
      allowed_actions: [],
    })
    expect(shown).toHaveTextContent('the review was decided on its page or in another chat')
    expect(buttons()).toHaveLength(0)
  })
})
