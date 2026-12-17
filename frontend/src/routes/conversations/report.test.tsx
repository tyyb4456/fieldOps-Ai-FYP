import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Prepared } from '@/features/conversations/queries'
import { CHAT_ID, chatPath, confirmationCard, conversation, FakeChat } from '@/test/chat'
import { asset, emptyLists, OLD_ID, openAs, similar } from '@/test/customer'
import { answerGet, answerPost, page, refusal } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

const TITLE = 'Report this problem?'
const DIFFERENT = 'It’s a different problem, send it'
const CONFIRM = `/conversations/${CHAT_ID}/actions/a1/confirm`
const TWO = [
  { id: 'a1', name: 'Green Hotel' },
  { id: 'a2', name: 'Blue Hotel' },
]

let chat: FakeChat

/** A new problem that the assistant has prepared. */
const report = (change: Partial<Prepared> = {}) =>
  confirmationCard(
    {
      kind: 'create_complaint',
      effect: 'created',
      complaint_id: null,
      complaint_reference: null,
      complaint_status: null,
      version: null,
      lines: [
        { key: 'equipment', label: 'Equipment', value: 'Water pump · PUMP-1' },
        { key: 'description', label: 'What is wrong', value: 'Pump band hai,\nshor bhi.' },
        { key: 'severity', label: 'How bad', value: 'not_working' },
      ],
      ...change,
    },
    TITLE,
  )

async function show(change: Partial<Prepared> = {}, accounts = TWO.slice(0, 1)) {
  chat = new FakeChat({ area: 'customer', scope: 'complaint', title: 'New conversation' })
  chat.post(report(change))
  openAs(chatPath('customer'), { accounts, chat: true })
  return screen.findByRole('group', { name: TITLE })
}

const card = () => screen.getByRole('group', { name: TITLE })
const press = (name: string) => userEvent.click(within(card()).getByRole('button', { name }))
const DONE: Partial<Prepared> = {
  state: 'done',
  complaint_id: 'c9',
  complaint_reference: 'FO-9',
  complaint_status: 'pending_admin_review',
  version: 1,
  similar_complaints: [],
  asks_for_account: false,
  allowed_actions: [],
}
const reports = () => answerPost(CONFIRM, () => Response.json(chat.decide(DONE)))

describe('a new problem on a card', () => {
  it('shows every word that is sent, and links to nothing yet', async () => {
    const shown = await show()
    const values = within(shown).getAllByRole('definition')
    expect(values.map((one) => one.textContent)).toEqual([
      'Water pump · PUMP-1',
      'Pump band hai,\nshor bhi.',
      'Not working',
    ])
    expect(shown).toHaveTextContent('Our team will get this report')
    expect(shown).not.toHaveTextContent('danger')
    expect(within(shown).queryByRole('link')).toBeNull()
    expect(
      within(shown)
        .getAllByRole('button')
        .map((one) => one.textContent),
    ).toEqual(['Send report', 'Don’t send it'])
  })

  it('says what to do first when somebody could get hurt', async () => {
    const shown = await show({
      lines: [{ key: 'severity', label: 'How bad', value: 'safety_risk' }],
    })
    expect(shown).toHaveTextContent('call the local emergency number')
  })

  it('becomes a complaint with its number and its status', async () => {
    await show()
    const sent = reports()

    await press('Send report')

    expect(await within(card()).findByText('FO-9')).toBeInTheDocument()
    expect(sent.map(({ body }) => body)).toEqual([{ seen_similar_complaint_ids: [] }])
    expect(card()).toHaveTextContent('Our team has your report.')
    expect(card()).toHaveTextContent('Being checked')
    expect(card()).toHaveTextContent('You can add photos and files on its page.')
    expect(within(card()).getByRole('link', { name: 'Open the complaint' })).toHaveAttribute(
      'href',
      '/customer/complaints/c9',
    )
    expect(within(card()).queryByRole('button')).toBeNull()
  })

  it('offers the form when it did not work', async () => {
    const shown = await show({
      state: 'failed',
      error_code: 'VALIDATION_FAILED',
      effect: null,
      allowed_actions: [],
    })
    expect(shown).toHaveTextContent('This did not work.')
    expect(within(shown).getByRole('link')).toHaveAttribute('href', '/customer/complaints/new')
  })
})

describe('similar complaints', () => {
  it('are named, and the button says that it is another problem', async () => {
    const shown = await show({ similar_complaints: [similar()] })
    const known = within(shown).getByRole('region', { name: 'Is it one of these?' })
    expect(known).toHaveTextContent('The pump is loud.')
    expect(known).toHaveTextContent('In progress')
    expect(within(known).getByRole('link', { name: 'FO-2' })).toHaveAttribute(
      'href',
      `/customer/complaints/${OLD_ID}`,
    )
    const sent = reports()
    await press(DIFFERENT)
    await within(card()).findByText('FO-9')
    expect(sent[0]!.body).toEqual({ seen_similar_complaint_ids: [OLD_ID] })
  })

  it('that are new stop it, and the person decides again', async () => {
    await show()
    const sent = answerPost(CONFIRM, ({ body }) => {
      if ((body.seen_similar_complaint_ids as string[]).length > 0) {
        return Response.json(chat.decide(DONE))
      }
      chat.decide({ similar_complaints: [similar()] })
      return refusal(409, 'POSSIBLE_DUPLICATE')
    })

    await press('Send report')

    expect(await within(card()).findByRole('alert')).toHaveTextContent('nothing was sent yet')
    expect(card()).toHaveTextContent('The pump is loud.')
    await press(DIFFERENT)
    await within(card()).findByText('FO-9')
    expect(sent[1]!.key).not.toBe(sent[0]!.key)
  })
})

describe('somebody with several accounts', () => {
  it('chooses one with the click', async () => {
    await show({ asks_for_account: true }, TWO)
    const sent = reports()

    await press('Send report')
    expect(sent).toHaveLength(0)
    const group = within(card()).getByRole('group', { name: 'Who is this for?' })
    expect(group).toHaveAccessibleDescription('Please choose one.')
    expect(within(group).getByRole('radio', { name: 'Green Hotel' })).toHaveFocus()

    await userEvent.click(within(group).getByRole('radio', { name: 'Blue Hotel' }))
    expect(group).not.toHaveAccessibleDescription()
    await press('Send report')
    await within(card()).findByText('FO-9')
    expect(sent[0]!.body).toEqual({ seen_similar_complaint_ids: [], customer_account_id: 'a2' })
  })
})

describe('the ways into such a chat', () => {
  it('from the list of chats, also when it is empty', async () => {
    answerGet('/conversations', () => page([]))
    openAs('/customer/conversations', { chat: true })
    await screen.findByText('No conversations yet')
    const opened = answerPost('/conversations', () => {
      chat = new FakeChat({ area: 'customer', scope: 'complaint', title: 'New conversation' })
      return Response.json(chat.now, { status: 201 })
    })

    await userEvent.click(screen.getByRole('button', { name: 'Report a problem in the chat' }))

    const messages = await screen.findByRole('region', { name: 'Messages' })
    await waitFor(() => expect(messages).toHaveTextContent('Tell us what is wrong'))
    expect(within(messages).getByRole('link', { name: 'use the form' })).toHaveAttribute(
      'href',
      '/customer/complaints/new',
    )
    expect(opened[0]!.body).toEqual({ scope: 'complaint', area: 'customer' })
  })

  it('from the form, and takes the equipment and the typed text along', async () => {
    emptyLists()
    answerGet('/me/assets', () => page([asset()]))
    openAs('/customer/complaints/new', { chat: true })
    await userEvent.click(await screen.findByRole('radio', { name: /^Water pump/ }))
    await userEvent.type(screen.getByRole('textbox', { name: 'What is wrong?' }), 'It drips.')
    const opened = answerPost('/conversations', () => {
      chat = new FakeChat({ area: 'customer', scope: 'complaint', title: 'New conversation' })
      return Response.json(chat.now, { status: 201 })
    })

    await userEvent.click(screen.getByRole('button', { name: 'Tell the assistant instead' }))

    expect(await screen.findByRole('textbox', { name: 'Your message' })).toHaveValue('It drips.')
    expect(opened[0]!.body).toEqual({ scope: 'complaint', area: 'customer', asset_id: 'asset-1' })
    // It is only typed. The person sends it.
    expect(chat.messages).toHaveLength(0)
  })

  it('are not there while nobody answers in the chat', async () => {
    emptyLists()
    openAs('/customer/complaints/new')
    await screen.findByRole('textbox', { name: 'What is wrong?' })
    expect(screen.queryByRole('button', { name: 'Tell the assistant instead' })).toBeNull()
  })

  it('keep the usual text in a chat about a complaint', async () => {
    chat = new FakeChat(
      conversation({ area: 'customer', scope: 'complaint', linked_complaint_id: 'c1' }),
    )
    openAs(chatPath('customer'), { chat: true })
    expect(await screen.findByText(/There are no messages yet/)).toBeInTheDocument()
  })
})
