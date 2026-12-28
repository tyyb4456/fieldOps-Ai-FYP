import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Complaint } from '@/features/complaints/queries'
import {
  complaint,
  emptyLists,
  entry,
  heading,
  ID,
  OLD_ID,
  openAs,
  question,
} from '@/test/customer'
import { answerGet, answerPost, page, refusal } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))
// The waiting time between two tries is not what is tested here.
vi.mock('@/lib/query/query-client', async (original) => {
  const real = await original<typeof import('@/lib/query/query-client')>()
  const createQueryClient = () => {
    const client = real.createQueryClient()
    const options = client.getDefaultOptions()
    client.setDefaultOptions({ ...options, mutations: { ...options.mutations, retryDelay: 1 } })
    return client
  }
  return { ...real, createQueryClient }
})

/** What the server has now. A test changes it like another person would. */
let current: Complaint

async function show(change: Partial<Complaint> = {}, person?: Parameters<typeof openAs>[1]) {
  current = complaint(change)
  answerGet('/complaints/:id', () => Response.json(current))
  const view = openAs(`/customer/complaints/${ID}`, person)
  await heading('FO-7')
  return view
}

beforeEach(emptyLists)

const press = (name: string | RegExp) => userEvent.click(screen.getByRole('button', { name }))
const dialog = () => within(screen.getByRole('dialog'))
const send = (name: string) => userEvent.click(dialog().getByRole('button', { name }))
const region = (name: string) => screen.getByRole('region', { name })
const dialogIsGone = () =>
  waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())

const REQUEST = {
  requested_at: '2026-12-02T09:00:00Z',
  reason: 'We bought a new one.',
  status: 'pending' as const,
  answer: null,
}

describe('what the page shows', () => {
  it('shows the problem, the notes and what happened', async () => {
    answerGet('/complaints/:id/timeline', () =>
      page([
        entry(),
        entry({
          id: 't2',
          previous_status: 'pending_admin_review',
          status: 'awaiting_customer_info',
          by: 'staff',
          actor_name: null,
          reason: 'Which floor?',
        }),
      ]),
    )
    await show({
      symptoms: { error_code: 'E42' },
      notes: [
        {
          note_id: 'n1',
          body: 'Worse at night.',
          author_name: 'Sam Lee',
          created_at: '2026-12-02T09:00:00Z',
        },
      ],
      related: {
        follow_up_of: { complaint_id: OLD_ID, display_reference: 'FO-2', status: 'completed' },
        duplicate_of: null,
        follow_ups: [],
      },
    })

    expect(screen.getByText('Being checked')).toBeInTheDocument()
    const facts = region('The problem')
    expect(facts).toHaveTextContent('Water is leaking.')
    expect(facts).toHaveTextContent('FlowTech FT-9 · PUMP-1 · Cellar')
    expect(facts).toHaveTextContent('Error codeE42')
    expect(region('Added details')).toHaveTextContent('Worse at night.')
    expect(within(region('Belongs together')).getByRole('link', { name: 'FO-2' })).toHaveAttribute(
      'href',
      `/customer/complaints/${OLD_ID}`,
    )
    const history = region('History')
    expect(await within(history).findByText('Problem reported')).toBeInTheDocument()
    expect(within(history).getByText('We asked a question')).toBeInTheDocument()
    expect(within(history).getByText(/Our team/)).toBeInTheDocument()
  })

  it('offers only what the API allows', async () => {
    await show({ allowed_actions: [] })

    for (const name of [/details/, /Reopen/, /cancel/i, /fixed/]) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
    expect(screen.queryByRole('link', { name: 'Report it again' })).not.toBeInTheDocument()
  })

  it('hides the inside of the organization, also from a customer who is an admin too', async () => {
    answerGet('/complaints/:id/timeline', () =>
      page([entry({ status: 'approved', by: 'staff', actor_name: 'Dana Boss' })]),
    )
    await show(
      {
        priority: 'urgent',
        allowed_actions: ['add_note', 'cancel', 'update', 'cancel_as_admin', 'mark_duplicate'],
        information_requests: [
          question({
            prompt: 'For the technician',
            kind: 'completion_details',
            allowed_actions: ['cancel_question'],
          }),
        ],
      },
      { roles: ['admin', 'customer'] },
    )

    expect(await screen.findByText(/Our team$/)).toBeInTheDocument()
    expect(screen.queryByText(/Dana Boss/)).not.toBeInTheDocument()
    expect(screen.queryByText(/urgent|priority/i)).not.toBeInTheDocument()
    expect(screen.queryByText('For the technician')).not.toBeInTheDocument()
    const buttons = within(screen.getByRole('main')).getAllByRole('button')
    expect(buttons.map((button) => button.textContent)).toEqual(['Add details', 'Cancel complaint'])
  })

  it('explains the end: reopen until a date, or report it again', async () => {
    const { unmount } = await show({
      status: 'completed',
      closed_by: 'system_timeout',
      allowed_actions: ['reopen'],
      reopen_deadline: '2026-12-24T12:00:00Z',
    })
    expect(screen.getByText(/because we did not hear from you/)).toBeInTheDocument()
    expect(screen.getByText(/You can reopen it until/)).toHaveTextContent('24 Dec 2026')
    unmount()

    await show({ status: 'completed', closed_by: 'admin', allowed_actions: ['report_again'] })
    expect(screen.getByRole('link', { name: 'Report it again' })).toHaveAttribute(
      'href',
      `/customer/complaints/new?follow_up=${ID}`,
    )
  })

  it('a cancelled one names the reason and where it goes on', async () => {
    await show({
      status: 'cancelled',
      cancel_reason_code: 'duplicate',
      cancel_reason_text: 'Same leak.',
      allowed_actions: [],
      related: {
        follow_up_of: null,
        duplicate_of: { complaint_id: OLD_ID, display_reference: 'FO-2', status: 'in_progress' },
        follow_ups: [],
      },
    })

    expect(screen.getByRole('link', { name: 'FO-2' })).toBeInTheDocument()
    expect(screen.getByText('Reason: Same leak.')).toBeInTheDocument()
  })

  it('says that the words and files of an old one were deleted', async () => {
    await show({
      status: 'completed',
      closed_by: 'customer',
      description: '',
      content_deleted_at: '2029-01-03T09:00:00Z',
      allowed_actions: ['report_again'],
    })

    const problem = within(region('The problem'))
    expect(problem.getByText(/were deleted on/)).toHaveTextContent(
      'What was written here, and the photos and files, were deleted on 3 Jan 2029.',
    )
    // What it was about stays, and it can still be reported again.
    expect(problem.getByText('Water pump')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Report it again' })).toBeInTheDocument()
  })

  it('says that a complaint does not exist', async () => {
    answerGet('/complaints/:id', () => refusal(404, 'NOT_FOUND'))
    openAs(`/customer/complaints/${ID}`)

    expect(await screen.findByText('This was not found')).toBeInTheDocument()
  })
})

describe('is it fixed?', () => {
  const WAITING: Partial<Complaint> = {
    status: 'awaiting_customer_confirmation',
    allowed_actions: ['add_note', 'confirm_resolution'],
    confirmation_due_at: '2026-12-20T09:00:00Z',
  }

  it('yes completes it', async () => {
    await show(WAITING)
    expect(region('Is it fixed?')).toHaveTextContent('we will close this on 20 Dec 2026')
    const sent = answerPost('/complaints/:id/resolution', () => {
      current = complaint({ status: 'completed', closed_by: 'customer', allowed_actions: [] })
      return Response.json({ status: 'completed', review_id: null })
    })

    await press('Yes, it’s fixed')

    expect(await screen.findByText('Thank you. The complaint is completed.')).toBeInTheDocument()
    expect(screen.getByText('You told us that the problem is fixed.')).toBeInTheDocument()
    expect(sent[0]!.body).toEqual({ outcome: 'fixed', expected_version: 3 })
    expect(sent[0]!.key).toBeTruthy()
  })

  it('no needs a reason, and nothing is sent without one', async () => {
    await show(WAITING)
    const sent = answerPost('/complaints/:id/resolution', () =>
      Response.json({ status: 'pending_admin_review', review_id: 'r1' }),
    )

    await press('No, still a problem')
    await send('Send')

    const text = dialog().getByRole('textbox', { name: 'What is still wrong?' })
    expect(text).toHaveAccessibleDescription('Tell us what is still wrong.')
    expect(text).toHaveFocus()
    expect(sent).toHaveLength(0)

    await userEvent.type(text, 'It still drips.')
    await send('Send')

    await dialogIsGone()
    expect(sent[0]!.body).toEqual({
      outcome: 'not_fixed',
      comment: 'It still drips.',
      expected_version: 3,
      evidence_ids: [],
    })
  })

  it('keeps the text when the complaint was closed in the meantime', async () => {
    await show(WAITING)
    answerPost('/complaints/:id/resolution', () => {
      current = complaint({
        status: 'completed',
        closed_by: 'system_timeout',
        version: 4,
        allowed_actions: ['reopen'],
      })
      return refusal(409, 'STALE_VERSION', { current_version: 4 })
    })
    await press('No, still a problem')
    await userEvent.type(dialog().getByRole('textbox'), 'It still drips.')
    await send('Send')

    expect(await dialog().findByRole('alert')).toHaveTextContent('Someone else changed this')
    expect(dialog().getByRole('textbox')).toHaveValue('It still drips.')
    expect(dialog().getByRole('status')).toHaveTextContent('not possible any more')
    expect(dialog().getByRole('button', { name: 'Send' })).toBeDisabled()

    await send('Close')
    expect(screen.getByText(/because we did not hear from you/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Reopen' })).toBeInTheDocument()
  })

  it('a conflict on yes is said, also when the question is gone', async () => {
    await show(WAITING)
    answerPost('/complaints/:id/resolution', () => {
      current = complaint({ status: 'completed', closed_by: 'customer', allowed_actions: [] })
      return refusal(409, 'COMPLAINT_STATE_CONFLICT', {}, 'It is finished already.')
    })

    await press('Yes, it’s fixed')

    expect(
      await screen.findByText('It is finished already. You now see the latest state.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Is it fixed?' })).not.toBeInTheDocument()
  })
})

describe('cancelling', () => {
  async function cancel(button: string) {
    await press(button)
    await userEvent.type(dialog().getByRole('textbox', { name: 'Why?' }), 'We bought a new one.')
    await send(button)
  }

  it('says that it is cancelled when the API says so', async () => {
    await show()
    const sent = answerPost('/complaints/:id/cancel', () => {
      current = complaint({ status: 'cancelled', allowed_actions: [] })
      return Response.json({ result: 'cancelled', status: 'cancelled', review_id: null })
    })

    await cancel('Cancel complaint')

    expect(await screen.findByText('FO-7 is cancelled.')).toBeInTheDocument()
    expect(sent[0]!.body).toEqual({ reason_text: 'We bought a new one.', expected_version: 3 })
    // Its button is gone, so the focus goes to the page.
    await waitFor(() => expect(screen.getByRole('main')).toHaveFocus())
  })

  it('never says cancelled when the API made a request of it', async () => {
    // The technician started after this page was loaded, so it still offers to cancel.
    await show()
    answerPost('/complaints/:id/cancel', () => {
      current = complaint({
        status: 'in_progress',
        allowed_actions: ['add_note'],
        cancellation_request: REQUEST,
      })
      return Response.json({
        result: 'cancellation_requested',
        status: 'in_progress',
        review_id: 'r1',
      })
    })

    await cancel('Cancel complaint')

    expect(await screen.findByText('We have asked our team to cancel it.')).toBeInTheDocument()
    expect(screen.queryByText('FO-7 is cancelled.')).not.toBeInTheDocument()
    expect(region('Your request to cancel')).toHaveTextContent('Our team decides')
    expect(screen.queryByRole('button', { name: /cancel/i })).not.toBeInTheDocument()
  })

  it('asks when work has started, and shows the answer later', async () => {
    await show({
      status: 'in_progress',
      allowed_actions: ['add_note', 'ask_to_cancel'],
      cancellation_request: { ...REQUEST, status: 'rejected', answer: 'We are nearly done.' },
    })

    expect(region('Your request to cancel')).toHaveTextContent('Answer: We are nearly done.')
    await press('Ask to cancel')
    expect(dialog().getByText(/our team decides/)).toBeInTheDocument()
  })

  it('after a conflict, the text goes out again with the new version and a new key', async () => {
    await show()
    const sent = answerPost('/complaints/:id/cancel', ({ body }) => {
      if (body.expected_version === 3) {
        current = complaint({ version: 4, status: 'approved' })
        return refusal(409, 'STALE_VERSION', { current_version: 4 })
      }
      return Response.json({ result: 'cancelled', status: 'cancelled', review_id: null })
    })

    await cancel('Cancel complaint')
    expect(await dialog().findByRole('alert')).toHaveTextContent('Someone else changed this')
    expect(dialog().getByRole('textbox')).toHaveValue('We bought a new one.')
    await send('Cancel complaint')

    await dialogIsGone()
    expect(sent.map(({ body }) => body.expected_version)).toEqual([3, 4])
    expect(sent[1]!.body.reason_text).toBe('We bought a new one.')
    expect(sent[0]!.key).not.toBe(sent[1]!.key)
  })
})

describe('adding details', () => {
  it('a broken connection keeps the text and the key', async () => {
    await show()
    let works = false
    const sent = answerPost('/complaints/:id/notes', () =>
      works ? Response.json({ note_id: 'n1' }, { status: 201 }) : Response.error(),
    )
    await press('Add details')
    await userEvent.type(dialog().getByRole('textbox'), 'It is louder now.')
    await send('Add details')
    expect(await dialog().findByRole('alert')).toHaveTextContent('could not be reached')

    works = true
    await send('Add details')

    expect(await screen.findByText('Your details were added to FO-7.')).toBeInTheDocument()
    expect(sent.length).toBeGreaterThan(1)
    expect(new Set(sent.map(({ key }) => key)).size).toBe(1)

    // The same words again are a new note.
    await dialogIsGone()
    await press('Add details')
    await userEvent.type(dialog().getByRole('textbox'), 'It is louder now.')
    await send('Add details')
    await dialogIsGone()
    expect(new Set(sent.map(({ key }) => key)).size).toBe(2)
  })

  it('shows a problem from the server beside the field', async () => {
    await show()
    answerPost('/complaints/:id/notes', () =>
      refusal(422, 'VALIDATION_FAILED', {
        fields: [{ field: 'body', problem: 'No links, please.' }],
      }),
    )
    await press('Add details')
    await userEvent.type(dialog().getByRole('textbox'), 'http://example.test')
    await send('Add details')

    const text = dialog().getByRole('textbox')
    await waitFor(() => expect(text).toHaveAccessibleDescription('No links, please.'))
    expect(text).toBeInvalid()
    expect(text).toHaveFocus()
    expect(dialog().queryByRole('alert')).not.toBeInTheDocument()
  })

  it('a tap beside the dialog does not lose the text, and closing gives the focus back', async () => {
    await show()
    await press('Add details')
    await userEvent.type(dialog().getByRole('textbox'), 'Long text')
    const overlay = screen.getByRole('dialog').previousElementSibling!
    await userEvent.setup({ pointerEventsCheck: 0 }).click(overlay)
    expect(dialog().getByRole('textbox')).toHaveValue('Long text')

    await userEvent.keyboard('{Escape}')

    await dialogIsGone()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Add details' })).toHaveFocus())
  })
})

describe('reopening', () => {
  const FINISHED: Partial<Complaint> = {
    status: 'completed',
    closed_by: 'customer',
    allowed_actions: ['reopen'],
  }

  it('sends the reason', async () => {
    await show(FINISHED)
    const sent = answerPost('/complaints/:id/reopen', () => {
      current = complaint()
      return Response.json({ status: 'pending_admin_review', review_id: 'r1' })
    })
    await press('Reopen')
    await userEvent.type(dialog().getByRole('textbox'), 'It is back.')
    await send('Reopen')

    expect(await screen.findByText('FO-7 is open again. Our team looks at it.')).toBeInTheDocument()
    expect(sent[0]!.body).toEqual({
      reason: 'It is back.',
      expected_version: 3,
      evidence_ids: [],
    })
  })

  it('too late: keeps the text and offers to report it again', async () => {
    await show(FINISHED)
    answerPost('/complaints/:id/reopen', () => {
      current = complaint({ status: 'completed', allowed_actions: ['report_again'] })
      return refusal(409, 'REOPEN_WINDOW_CLOSED', { hint: 'follow_up' }, 'It is too late.')
    })
    await press('Reopen')
    await userEvent.type(dialog().getByRole('textbox'), 'It is back.')
    await send('Reopen')

    expect(await dialog().findByRole('alert')).toHaveTextContent('It is too late.')
    expect(dialog().getByRole('textbox')).toHaveValue('It is back.')
    await send('Close')
    expect(screen.getByRole('link', { name: 'Report it again' })).toBeInTheDocument()
  })
})

describe('answering a question', () => {
  const asks = (change: Parameters<typeof question>[0] = {}) =>
    show({ status: 'awaiting_customer_info', information_requests: [question(change)] })

  it('sends the answer', async () => {
    await asks()
    const sent = answerPost('/information-requests/:id/responses', () => {
      current = complaint()
      return Response.json({}, { status: 201 })
    })
    await press('Answer')
    expect(dialog().getByText('Which floor is it on?')).toBeInTheDocument()
    await send('Send answer')
    expect(dialog().getByRole('textbox')).toHaveAccessibleDescription('This is required.')
    await userEvent.type(dialog().getByRole('textbox'), 'The third.')
    await send('Send answer')

    expect(await screen.findByText('Thank you. Our team has your answer.')).toBeInTheDocument()
    expect(sent.map(({ body }) => body)).toEqual([
      { answers: { details: 'The third.' }, evidence_ids: [] },
    ])
  })

  it('keeps the question and the text when a colleague was faster', async () => {
    await asks()
    answerPost('/information-requests/:id/responses', () => {
      current = complaint()
      return refusal(409, 'INFORMATION_REQUEST_NOT_OPEN', {}, 'This was answered already.')
    })
    await press('Answer')
    await userEvent.type(dialog().getByRole('textbox'), 'The third.')
    await send('Send answer')

    expect(await dialog().findByRole('alert')).toHaveTextContent('answered already')
    expect(dialog().getByText('Which floor is it on?')).toBeInTheDocument()
    expect(dialog().getByRole('textbox')).toHaveValue('The third.')
    expect(dialog().getByRole('button', { name: 'Send answer' })).toBeDisabled()
    expect(screen.queryByText('We have a question')).not.toBeInTheDocument()
  })

  it('asks for what the question needs, in the right types', async () => {
    const field = { label: '', type: 'string' as const, required: true, hint: null, options: [] }
    await asks({
      fields: [
        { ...field, key: 'count', label: 'How many?', type: 'number' },
        { ...field, key: 'runs', label: 'Does it run?', type: 'boolean' },
        {
          ...field,
          key: 'place',
          label: 'Where?',
          type: 'choice',
          options: ['roof', 'ground_floor'],
        },
        { ...field, key: 'more', label: 'Anything else?', required: false },
      ],
    })
    const sent = answerPost('/information-requests/:id/responses', () =>
      refusal(422, 'MISSING_FIELDS', {
        missing_fields: ['more'],
        fields: [{ field: 'more', problem: 'This is required.' }],
      }),
    )
    await press('Answer')
    const count = dialog().getByRole('textbox', { name: 'How many?' })
    await userEvent.type(count, 'two')
    await send('Send answer')
    expect(count).toHaveAccessibleDescription('Write a number.')
    await userEvent.clear(count)
    await userEvent.type(count, '2')
    await userEvent.click(dialog().getByRole('radio', { name: 'No' }))
    await userEvent.click(dialog().getByRole('radio', { name: 'Ground floor' }))
    await send('Send answer')

    const more = dialog().getByRole('textbox', { name: /Anything else/ })
    await waitFor(() => expect(more).toHaveAccessibleDescription('This is required.'))
    expect(sent[0]!.body).toEqual({
      answers: { count: 2, runs: false, place: 'ground_floor' },
      evidence_ids: [],
    })
  })
})
