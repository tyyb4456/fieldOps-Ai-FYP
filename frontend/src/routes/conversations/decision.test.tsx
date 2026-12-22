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

const ASSIGN = 'Assign a technician to complaint FO-7?'
const assignment: Partial<Prepared> = {
  effect: 'approved',
  lines: [],
  review: { id: 'r1', type: 'assignment_review', kind: null, decision: 'approved' },
  technician: { id: 't1', name: 'Ali Khan' },
}
const pressOn = (title: string, name: string) =>
  userEvent.click(within(screen.getByRole('group', { name: title })).getByRole('button', { name }))

describe('the choice of a technician', () => {
  it('names the technician, and assigns nobody before the backend says so', async () => {
    const shown = await show(assignment, ASSIGN)
    expect(shown).toHaveTextContent('TechnicianAli Khan')
    const sent = answers('confirm', { state: 'done' })

    await pressOn(ASSIGN, 'Assign technician')

    await waitFor(() =>
      expect(screen.getByRole('group', { name: ASSIGN })).toHaveTextContent(
        'You confirmed this. Ali Khan has the job.',
      ),
    )
    expect(sent.map(({ body }) => body)).toEqual([{ expected_version: 1 }])
  })

  it('says why the technician could not take the job', async () => {
    await show(assignment, ASSIGN)
    answers('confirm', {
      state: 'failed',
      effect: null,
      error_code: 'TECHNICIAN_NOT_ELIGIBLE',
      not_eligible: {
        reasons: ['missing_skill', 'job_cap_reached'],
        missing_skills: ['PUMPS'],
        expired_skills: [],
      },
    })

    await pressOn(ASSIGN, 'Assign technician')

    const card = await screen.findByRole('group', { name: ASSIGN })
    await waitFor(() => expect(card).toHaveTextContent('Does not have this skill: Pumps.'))
    expect(card).toHaveTextContent('Has enough jobs already.')
    expect(card).toHaveTextContent('Nothing was decided by this card.')
    expect(within(card).queryAllByRole('button')).toHaveLength(0)
  })

  it('can reject all of them', async () => {
    const title = 'Reject all technicians for complaint FO-7?'
    const shown = await show(
      {
        review: { id: 'r1', type: 'assignment_review', kind: null, decision: 'rejected' },
      },
      title,
    )
    expect(shown).toHaveTextContent('a new review waits for you')
    expect(within(shown).getByRole('button', { name: 'Reject all technicians' })).toBeEnabled()
  })
})

describe('releasing a technician', () => {
  const RELEASE = 'Release the technician of complaint FO-7?'
  const release: Partial<Prepared> = {
    kind: 'release_assignment',
    effect: 'released',
    version: 4,
    lines: [{ key: 'reason', label: 'Reason', value: 'Wo bemar hai.' }],
    review: null,
    technician: { id: 't1', name: 'Ali Khan' },
    job: { id: 'w1', reference: 'WO-3', status: 'in_progress' },
  }

  it('shows who loses which job, and confirms with the version of the job', async () => {
    const shown = await show(release, RELEASE)
    expect(shown).toHaveTextContent('Ali Khan')
    expect(shown).toHaveTextContent('WO-3 (In progress)')
    expect(shown).toHaveTextContent('Wo bemar hai.')
    expect(within(shown).queryByRole('link', { name: 'Open the review' })).toBeNull()
    const sent = answers('confirm', { state: 'done' })

    await pressOn(RELEASE, 'Release technician')

    await waitFor(() =>
      expect(screen.getByRole('group', { name: RELEASE })).toHaveTextContent(
        'The technician no longer has the job.',
      ),
    )
    expect(sent.map(({ body }) => body)).toEqual([{ expected_version: 4 }])
  })

  it('says that somebody was released elsewhere', async () => {
    const shown = await show(
      {
        ...release,
        state: 'ended',
        end_reason: 'released_elsewhere',
        effect: null,
        allowed_actions: [],
      },
      RELEASE,
    )
    expect(shown).toHaveTextContent('the technician was released on the page of the job')
  })
})

describe('changing a complaint', () => {
  it('shows the new and the old values in words', async () => {
    const title = 'Change complaint FO-7?'
    const shown = await show(
      {
        kind: 'change_complaint',
        effect: 'changed',
        lines: [],
        review: null,
        changes: [
          { field: 'priority', old: 'normal', new: 'high' },
          { field: 'severity', old: null, new: 'safety_risk' },
          { field: 'asset', old: 'Pump', new: 'Boiler · B-2' },
        ],
      },
      title,
    )
    expect(
      within(shown)
        .getAllByRole('definition')
        .map((one) => one.textContent),
    ).toEqual([
      'High (before: Normal)',
      'Safety risk (before: not known)',
      'Boiler · B-2 (before: Pump)',
    ])
    answerPost(path('confirm'), () => refusal(409, 'STALE_VERSION'))

    await pressOn(title, 'Save the change')

    expect(await within(shown).findByRole('alert')).toHaveTextContent('The complaint has changed')
  })
})
