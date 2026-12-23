import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http } from 'msw'
import type { Complaint } from '@/features/complaints/queries'
import { blocker, assigned, emptyAdmin, JOB_ID, openAsAdmin, report, workOrder } from '@/test/admin'
import { complaint, entry, heading, ID, listed, OLD_ID, question } from '@/test/customer'
import { answerGet, answerPost, page, refusal, server, url } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

/** What the server has now. A test changes it like another person would. */
let current: Complaint

beforeEach(emptyAdmin)

async function show(change: Partial<Complaint> = {}) {
  current = complaint({
    priority: 'normal',
    allowed_actions: ['update', 'cancel_as_admin', 'mark_duplicate'],
    ...change,
  })
  answerGet('/complaints/:id', () => Response.json(current))
  openAsAdmin(`/admin/complaints/${ID}`)
  await heading('FO-7')
}

/** Answers every PATCH, and keeps what was sent. */
function answerPatch(answer: (body: Record<string, unknown>) => Response) {
  const sent: { key: string | null; body: Record<string, unknown> }[] = []
  server.use(
    http.patch(url('/admin/complaints/:id'), async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>
      sent.push({ key: request.headers.get('Idempotency-Key'), body })
      return answer(body)
    }),
  )
  return sent
}

const press = (name: string) => userEvent.click(screen.getByRole('button', { name }))
const dialog = () => within(screen.getByRole('dialog'))
const send = (name: string) => userEvent.click(dialog().getByRole('button', { name }))
const write = (name: string | RegExp, text: string) =>
  userEvent.type(dialog().getByRole('textbox', { name }), text)
const choose = (name: string, option: string) =>
  userEvent.selectOptions(dialog().getByRole('combobox', { name }), option)
const region = (name: string) => screen.getByRole('region', { name })
const dialogIsGone = () =>
  waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())

describe('what the page shows', () => {
  it('names the staff, the priority, the job and its report', async () => {
    answerGet('/complaints/:id/timeline', () =>
      page([
        entry(),
        entry({ id: 't2', status: 'approved', by: 'staff', actor_name: 'Dana Boss' }),
      ]),
    )
    answerGet('/work-orders/:id', () =>
      Response.json(
        workOrder({
          assignment_history: [
            assigned({ assignment_id: 'as-0', technician_name: 'Carol Diaz', status: 'cancelled' }),
            assigned(),
          ],
          reports: [report()],
        }),
      ),
    )
    await show({
      priority: 'urgent',
      status: 'in_progress',
      work_orders: [{ work_order_id: JOB_ID, display_reference: 'WO-3', status: 'in_progress' }],
    })

    expect(region('The problem')).toHaveTextContent('PriorityUrgent')
    expect(await screen.findByText(/Dana Boss/)).toBeInTheDocument()
    const job = within(region('Work order WO-3'))
    expect(await job.findByText('Carol Diaz')).toBeInTheDocument()
    expect(region('Work order WO-3')).toHaveTextContent('TechnicianAmir Raza')
    expect(region('Work order WO-3')).toHaveTextContent('Skills neededPumps, HVAC (good to have)')
    expect(region('Work order WO-3')).toHaveTextContent('Changed the seal.')
    expect(job.getByRole('button', { name: 'Take the job from Amir Raza' })).toBeInTheDocument()
  })

  it('says why the technician cannot go on, and why not before', async () => {
    answerGet('/work-orders/:id', () =>
      Response.json(
        workOrder({
          blocker: blocker(),
          earlier_blockers: [
            blocker({
              blocker_id: 'b0',
              reason: 'no_access',
              description: 'The cellar was locked.',
              ended_at: '2026-12-02',
              ended_how: 'by_technician',
            }),
          ],
        }),
      ),
    )
    await show({
      status: 'in_progress',
      work_orders: [{ work_order_id: JOB_ID, display_reference: 'WO-3', status: 'in_progress' }],
    })

    expect(
      await screen.findByRole('region', { name: 'The technician cannot go on' }),
    ).toHaveTextContent('A part is missing: The new seal is not here.')
    expect(region('Work order WO-3')).toHaveTextContent('The cellar was locked.')
    // Only the technician can end it.
    expect(screen.queryByRole('button', { name: 'I can go on' })).not.toBeInTheDocument()
  })

  it('links to every decision that waits', async () => {
    await show({
      status: 'pending_report_review',
      pending_reviews: [
        { review_id: 'r1', type: 'cancellation_request' },
        { review_id: 'r2', type: 'report_review' },
      ],
    })
    const waiting = within(region('Needs your decision'))
    expect(waiting.getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual([
      '/admin/reviews/r1',
      '/admin/reviews/r2',
    ])
  })

  it('offers only what the API allows, and nothing that belongs to a customer', async () => {
    await show({
      status: 'completed',
      closed_by: 'customer',
      allowed_actions: ['add_note', 'reopen'],
    })

    expect(screen.getByText('The customer said that the problem is fixed.')).toBeInTheDocument()
    expect(within(screen.getByRole('main')).queryByRole('button')).not.toBeInTheDocument()
  })
})

describe('changing priority or severity', () => {
  it('sends only what was changed', async () => {
    await show()
    const sent = answerPatch(() => {
      current = { ...current, priority: 'urgent', version: 4 }
      return Response.json({})
    })
    await press('Change priority or severity')
    await send('Save')
    expect(dialog().getByText('Change something first.')).toBeInTheDocument()
    expect(sent).toHaveLength(0)
    await choose('Priority', 'Urgent')
    await send('Save')

    expect(await screen.findByText('FO-7 was changed.')).toBeInTheDocument()
    expect(sent[0]!.body).toEqual({ expected_version: 3, priority: 'urgent' })
    expect(sent[0]!.key).toBeTruthy()
    expect(region('The problem')).toHaveTextContent('PriorityUrgent')
  })

  it('after a conflict, it keeps the choice and does not undo the other change', async () => {
    await show()
    const sent = answerPatch((body) => {
      if (body.expected_version === 3) {
        current = { ...current, severity: 'safety_risk', version: 4 }
        return refusal(409, 'STALE_VERSION', { current_version: 4 })
      }
      return Response.json({})
    })
    await press('Change priority or severity')
    await choose('Priority', 'High')
    await send('Save')
    expect(await dialog().findByRole('alert')).toHaveTextContent('Someone else changed this')
    expect(dialog().getByRole('combobox', { name: 'Priority' })).toHaveValue('high')
    await send('Save')

    await dialogIsGone()
    expect(sent.map(({ body }) => body)).toEqual([
      { expected_version: 3, priority: 'high' },
      { expected_version: 4, priority: 'high' },
    ])
  })
})

describe('cancelling', () => {
  it('needs a reason that the customer reads', async () => {
    await show()
    const sent = answerPost('/admin/complaints/:id/cancel', () => {
      current = complaint({ status: 'cancelled', allowed_actions: [] })
      return Response.json({ result: 'cancelled', status: 'cancelled', review_id: null })
    })
    await press('Cancel complaint')
    await send('Cancel complaint')
    expect(dialog().getByRole('textbox')).toHaveAccessibleDescription(/Tell the customer why/)
    await write('Why?', 'Wrong company.')
    await send('Cancel complaint')

    expect(await screen.findByText('FO-7 is cancelled.')).toBeInTheDocument()
    expect(sent.map(({ body }) => body)).toEqual([
      { reason_code: 'admin_decision', reason_text: 'Wrong company.', expected_version: 3 },
    ])
  })

  it('keeps the reason when a report came in the meantime', async () => {
    await show()
    answerPost('/admin/complaints/:id/cancel', () => {
      current = complaint({ status: 'pending_report_review', allowed_actions: ['update'] })
      return refusal(409, 'COMPLAINT_STATE_CONFLICT', {}, 'There is a report.')
    })
    await press('Cancel complaint')
    await write('Why?', 'Wrong company.')
    await send('Cancel complaint')

    expect(await dialog().findByRole('alert')).toHaveTextContent('There is a report.')
    expect(dialog().getByRole('textbox')).toHaveValue('Wrong company.')
    expect(dialog().getByRole('button', { name: 'Cancel complaint' })).toBeDisabled()
  })
})

describe('marking a duplicate', () => {
  const ORIGINAL = listed({
    complaint_id: OLD_ID,
    display_reference: 'FO-2',
    status: 'in_progress',
    description: 'The pump leaks.',
  })

  it('searches, keeps the choice, and sends it', async () => {
    await show()
    const asked = answerGet('/admin/complaints/:id/possible-originals', ({ url: address }) =>
      page(address.includes('q=') ? [] : [ORIGINAL]),
    )
    const sent = answerPost('/admin/complaints/:id/cancel', () => {
      current = complaint({
        status: 'cancelled',
        allowed_actions: [],
        related: {
          follow_up_of: null,
          duplicate_of: { complaint_id: OLD_ID, display_reference: 'FO-2', status: 'in_progress' },
          follow_ups: [],
        },
      })
      return Response.json({ result: 'cancelled', status: 'cancelled', review_id: null })
    })
    await press('Mark as duplicate')
    const original = await dialog().findByRole('radio', { name: /^FO-2 · In progress/ })
    await send('Mark as duplicate')
    expect(dialog().getByText('Choose the complaint that goes on.')).toBeInTheDocument()
    expect(original).toHaveFocus()
    await userEvent.click(original)
    await userEvent.type(dialog().getByRole('searchbox'), 'boiler')
    expect(await dialog().findByText('Nothing was found for “boiler”.')).toBeInTheDocument()
    expect(dialog().getByRole('radio', { name: /^FO-2/ })).toBeChecked()
    expect(asked).toHaveLength(2)
    await write(/Message to the customer/, 'Same pump.')
    await send('Mark as duplicate')

    expect(await screen.findByText('FO-7 is closed. The work goes on in FO-2.')).toBeInTheDocument()
    expect(sent.map(({ body }) => body)).toEqual([
      {
        reason_code: 'duplicate',
        duplicate_of_complaint_id: OLD_ID,
        reason_text: 'Same pump.',
        expected_version: 3,
      },
    ])
    expect(screen.getByRole('link', { name: 'FO-2' })).toHaveAttribute(
      'href',
      `/admin/complaints/${OLD_ID}`,
    )
  })

  it('says when there is nothing to choose', async () => {
    await show()
    await press('Mark as duplicate')
    expect(await dialog().findByText(/This customer has no other complaint/)).toBeInTheDocument()
  })

  it('keeps everything after a conflict', async () => {
    await show()
    answerGet('/admin/complaints/:id/possible-originals', () => page([ORIGINAL]))
    answerPost('/admin/complaints/:id/cancel', () =>
      refusal(409, 'STALE_VERSION', { current_version: 4 }),
    )
    await press('Mark as duplicate')
    await userEvent.click(await dialog().findByRole('radio', { name: /^FO-2/ }))
    await write(/Message to the customer/, 'Same pump.')
    await send('Mark as duplicate')

    expect(await dialog().findByRole('alert')).toHaveTextContent('Someone else changed this')
    expect(dialog().getByRole('radio', { name: /^FO-2/ })).toBeChecked()
    expect(dialog().getByRole('textbox', { name: /Message/ })).toHaveValue('Same pump.')
  })
})

describe('an open question', () => {
  const asks = () =>
    show({
      status: 'awaiting_customer_info',
      information_requests: [question({ allowed_actions: ['cancel_question'] })],
    })

  it('can be withdrawn with a reason', async () => {
    await asks()
    expect(region('Open questions')).toHaveTextContent('Asked the customer')
    const sent = answerPost('/information-requests/:id/cancel', () => {
      current = complaint({ pending_reviews: [{ review_id: 'r1', type: 'complaint_review' }] })
      return Response.json({})
    })
    await press('Withdraw question')
    expect(dialog().getByText('Which floor is it on?')).toBeInTheDocument()
    await write('Why?', 'They called us.')
    await send('Withdraw question')

    expect(await screen.findByText('The question was withdrawn.')).toBeInTheDocument()
    expect(sent.map(({ body }) => body)).toEqual([{ reason: 'They called us.' }])
    expect(screen.getByRole('link', { name: 'Check the complaint' })).toBeInTheDocument()
  })

  it('was answered in the meantime: keeps the text', async () => {
    await asks()
    answerPost('/information-requests/:id/cancel', () => {
      current = complaint()
      return refusal(409, 'INFORMATION_REQUEST_NOT_OPEN', {}, 'This was answered already.')
    })
    await press('Withdraw question')
    await write('Why?', 'They called us.')
    await send('Withdraw question')

    expect(await dialog().findByRole('alert')).toHaveTextContent('answered already')
    expect(dialog().getByRole('textbox')).toHaveValue('They called us.')
    expect(dialog().getByRole('button', { name: 'Withdraw question' })).toBeDisabled()
  })

  it('cannot be withdrawn when the API does not say so', async () => {
    await show({ information_requests: [question({ allowed_actions: [] })] })
    expect(screen.queryByRole('button', { name: 'Withdraw question' })).not.toBeInTheDocument()
  })
})

it('taking a job away keeps the reason after a conflict', async () => {
  let job = workOrder()
  answerGet('/work-orders/:id', () => Response.json(job))
  await show({
    work_orders: [{ work_order_id: JOB_ID, display_reference: 'WO-3', status: 'in_progress' }],
  })
  answerPost('/work-orders/:id/release', () => {
    job = workOrder({ status: 'completed', allowed_actions: [], assignment: null })
    return refusal(409, 'WORK_ORDER_STATE_CONFLICT', {}, 'The job is finished.')
  })
  await userEvent.click(await screen.findByRole('button', { name: 'Take the job from Amir Raza' }))
  await write('Why?', 'On holiday.')
  await send('Take the job away')

  expect(await dialog().findByRole('alert')).toHaveTextContent('The job is finished.')
  expect(dialog().getByRole('textbox')).toHaveValue('On holiday.')
  expect(screen.getByRole('dialog', { name: 'Take the job from Amir Raza?' })).toBeInTheDocument()
  expect(dialog().getByRole('button', { name: 'Take the job away' })).toBeDisabled()
})
