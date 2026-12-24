import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Prepared } from '@/features/conversations/queries'
import { chatPath, CHAT_ID, confirmationCard, FakeChat } from '@/test/chat'
import { openAs, savedFile } from '@/test/customer'
import { answerPost, answerUpload, refusal } from '@/test/server'
import { emptyTechnician } from '@/test/technician'

vi.mock('@clerk/react', () => import('@/test/clerk'))

let chat: FakeChat
const TITLE = 'Send the report for WO-3?'

const report: Partial<Prepared> = {
  id: 'j1',
  kind: 'submit_completion',
  effect: 'report_sent',
  version: 4,
  job: { id: 'w1', reference: 'WO-3', status: 'in_progress' },
  said: 'Ab theek chal raha hai.',
  lines: [
    { key: 'outcome', label: 'Is the problem fixed?', value: 'fixed' },
    { key: 'work_performed', label: 'What did you do?', value: 'Seal badal di.\nCleaned.' },
  ],
}
const blocker: Partial<Prepared> = {
  ...report,
  kind: 'report_blocker',
  effect: 'blocker_reported',
  said: null,
  lines: [
    { key: 'reason', label: 'What is in the way?', value: 'no_access' },
    { key: 'description', label: 'In your words', value: 'Chabi nahi hai.' },
  ],
}
const files: Partial<Prepared> = {
  ...report,
  kind: 'add_files',
  effect: 'files_added',
  said: null,
  lines: [],
}

async function show(action: Partial<Prepared> = {}) {
  emptyTechnician()
  chat = new FakeChat({
    area: 'technician',
    scope: 'work_order',
    title: 'Job WO-3',
    linked_work_order_id: 'w1',
    linked_work_order_reference: 'WO-3',
  })
  chat.post(confirmationCard({ ...report, ...action }, TITLE))
  openAs(chatPath('technician'), { roles: ['technician'], accounts: [], chat: true })
  return screen.findByRole('group', { name: TITLE })
}

const card = () => screen.getByRole('group', { name: TITLE })
const buttons = () => within(card()).queryAllByRole('button')
const press = (name: string) => userEvent.click(within(card()).getByRole('button', { name }))
const path = (button: 'confirm' | 'refuse') => `/conversations/${CHAT_ID}/actions/j1/${button}`
const answers = (button: 'confirm' | 'refuse', now: Partial<Prepared>) =>
  answerPost(path(button), () => Response.json(chat.decide({ allowed_actions: [], ...now })))

describe('a card that waits for the technician', () => {
  it('shows the whole report, and where they said that it is fixed', async () => {
    const shown = await show()

    expect(shown).toHaveClass('bg-attention')
    expect(shown).toHaveTextContent('Our team will get this report and check it.')
    expect(shown).toHaveTextContent('This will be sent:')
    expect(
      within(shown)
        .getAllByRole('definition')
        .map((one) => one.textContent),
    ).toEqual(['Fixed', 'You wrote: “Ab theek chal raha hai.”', 'Seal badal di.\nCleaned.'])
    expect(shown).toHaveTextContent('A written “yes” sends nothing.')
    expect(shown).toHaveTextContent('Is something wrong or missing?')
    expect(buttons().map((one) => one.textContent)).toEqual(['Send report', 'Don’t send it'])
    expect(within(shown).getByRole('link', { name: 'Open the job' })).toHaveAttribute(
      'href',
      '/technician/jobs/w1',
    )
  })

  it.each([
    [blocker, 'Tell our team', 'No access to the place or the equipment'],
    [
      {
        ...report,
        kind: 'answer_question',
        effect: 'answered',
        question: 'Which parts did you use?',
      },
      'Send answer',
      'Our question: Which parts did you use?',
    ],
    [files, 'Add photos and files', 'The customer cannot.'],
  ] as const)('names its button', async (action, button, text) => {
    const shown = await show(action as Partial<Prepared>)
    expect(buttons()[0]).toHaveTextContent(button)
    expect(shown).toHaveTextContent(text)
  })
})

describe('the buttons', () => {
  it('confirm with the version of the job', async () => {
    await show()
    const sent = answers('confirm', { state: 'done' })

    await press('Send report')

    await waitFor(() => expect(buttons()).toHaveLength(0))
    expect(card()).toHaveTextContent('Your report was sent, and our team checks it.')
    expect(card()).toHaveTextContent('This was sent:')
    expect(sent.map(({ body }) => body)).toEqual([{ expected_version: 4 }])
  })

  it('say no', async () => {
    await show(blocker)
    answers('refuse', { state: 'refused', effect: null })

    await press('Don’t send it')

    await waitFor(() => expect(buttons()).toHaveLength(0))
    expect(card()).toHaveTextContent('You said no. Our team was not told.')
  })

  it('say what an old version means, and keep the card', async () => {
    await show()
    answerPost(path('confirm'), () => refusal(409, 'STALE_VERSION'))

    await press('Send report')

    expect(await within(card()).findByRole('alert')).toHaveTextContent(
      'The job has changed, so nothing was sent.',
    )
    expect(buttons()).toHaveLength(2)
  })
})

describe('photos and files', () => {
  const choose = async () =>
    userEvent.upload(
      await screen.findByTestId('choose-files'),
      new File([new Uint8Array(500)], 'seal.jpg', { type: 'image/jpeg' }),
    )
  const close = (name: string) =>
    userEvent.click(within(screen.getByRole('dialog')).getAllByRole('button', { name })[0]!)

  it('are chosen in the dialog of the job, and then the card is done', async () => {
    await show(files)
    const uploads = answerUpload('/work-orders/:id/files', () =>
      Response.json(savedFile({ by: 'technician', used_for: 'job' }), { status: 201 }),
    )
    const sent = answers('confirm', {
      state: 'done',
      lines: [{ key: 'files', label: 'Photos and files', value: 'seal.jpg' }],
    })

    await press('Add photos and files')
    expect(screen.getByRole('dialog', { name: 'Photos and files for WO-3' })).toBeInTheDocument()
    expect(sent).toHaveLength(0)
    await choose()
    await screen.findByText('1 of 1 sent.')
    await close('Done')

    await waitFor(() => expect(buttons()).toHaveLength(0))
    expect(uploads).toHaveLength(1)
    expect(card()).toHaveTextContent('You added photos or files to the job.')
    expect(card()).toHaveTextContent('seal.jpg')
  })

  it('leave the card open when nothing was added', async () => {
    await show(files)
    const sent = answers('confirm', { state: 'done' })

    await press('Add photos and files')
    await close('Close')

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(sent).toHaveLength(0)
    expect(buttons()).toHaveLength(2)
  })
})

describe('a card that has ended', () => {
  it.each([
    ['ended', { end_reason: 'already_blocked' }, 'our team knows already that you cannot go on'],
    ['ended', { end_reason: 'reported_elsewhere' }, 'on the page of the job or in another chat'],
    ['ended', { end_reason: 'job_changed' }, 'something was written down on the job since'],
    ['ended', { end_reason: 'not_possible' }, 'not possible any more'],
    ['ended', { end_reason: 'expired' }, 'nobody confirmed it in time'],
    [
      'failed',
      { error_code: 'WORK_ORDER_STATE_CONFLICT' },
      'the job has changed. Nothing was sent by this card.',
    ],
    ['failed', { error_code: 'ALREADY_BLOCKED' }, 'Our team knows already'],
    ['failed', { error_code: 'SOMETHING_NEW' }, 'This did not work. Nothing was sent'],
  ] as const)('says why: %s %o', async (state, more, text) => {
    const shown = await show({ state, effect: null, allowed_actions: [], ...more })
    expect(shown).toHaveTextContent(text)
    expect(shown).toHaveTextContent('This was not sent:')
    expect(shown).not.toHaveClass('bg-attention')
    expect(buttons()).toHaveLength(0)
  })
})
