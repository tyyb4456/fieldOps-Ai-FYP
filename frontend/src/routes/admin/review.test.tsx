import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Review } from '@/features/admin/queries'
import type { Complaint } from '@/features/complaints/queries'
import type { WorkOrder } from '@/features/work-orders/queries'
import type { Schemas } from '@/lib/api/client'
import { source } from '@/test/chat'
import {
  assigned,
  emptyAdmin,
  investigation,
  JOB_ID,
  openAsAdmin,
  report,
  review,
  REVIEW_ID,
  technician,
  workOrder,
} from '@/test/admin'
import { skill } from '@/test/admin-setup'
import { complaint, heading, ID, savedFile } from '@/test/customer'
import { answerGet, answerPost, answerPut, page, refusal } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

/** What the server has now. A test changes it like another person would. */
let current: Review
let whole: Complaint

beforeEach(() => {
  emptyAdmin()
  whole = complaint({ status: 'approved' })
  answerGet('/reviews/:id', () => Response.json(current))
  answerGet('/complaints/:id', () => Response.json(whole))
})

async function show(change: Partial<Review> = {}) {
  current = review(change)
  openAsAdmin(`/admin/reviews/${REVIEW_ID}`)
  await heading(/FO-7$/)
}

const button = (name: string | RegExp) => screen.getByRole('button', { name })
const press = (name: string | RegExp) => userEvent.click(button(name))
const dialog = () => within(screen.getByRole('dialog'))
const send = (name: string) => userEvent.click(dialog().getByRole('button', { name }))
const write = (text: string) => userEvent.type(dialog().getByRole('textbox'), text)
const region = (name: string) => screen.getByRole('region', { name })
const decisions = () =>
  within(region('Your decision'))
    .queryAllByRole('button')
    .map((one) => one.textContent)

/** The server saves it. After that, the review is decided. */
function saves(path = '/reviews/:id/decision') {
  return answerPost(path, ({ body }) => {
    current = {
      ...current,
      status: 'approved',
      allowed_actions: [],
      technicians: null,
      decision: {
        decision_id: 'd1',
        decision: body.decision as Schemas['Decision'],
        comment: (body.comment as string | undefined) ?? null,
        decided_by: 'Sam Lee',
        recorded_at: '2026-12-02T09:00:00Z',
      },
    }
    return Response.json({ status: 'recorded', workflow_resume: 'scheduled' })
  })
}

describe('a complaint', () => {
  it('approve: says that the next step runs in the background, and shows it by itself', async () => {
    await show()
    const sent = saves()
    await press('Approve')
    await send('Approve')

    expect(
      await screen.findByText('Approved. The next step runs in the background.'),
    ).toBeInTheDocument()
    expect(await screen.findByText('The next step runs in the background')).toBeInTheDocument()
    expect(region('Already decided')).toHaveTextContent('Approved')
    expect(sent[0]!.body).toEqual({ decision: 'approve', comment: null, expected_version: 5 })
    expect(sent[0]!.key).toBeTruthy()

    // The workflow has taken its steps. Nobody presses anything.
    whole = complaint({
      status: 'pending_assignment_approval',
      version: 6,
      pending_reviews: [{ review_id: 'r-next', type: 'assignment_review' }],
    })
    expect(await screen.findByRole('link', { name: 'Choose a technician' })).toHaveAttribute(
      'href',
      '/admin/reviews/r-next',
    )
  })

  it.each([
    ['Reject', 'Reject', 'reject', 'Tell the customer why.'],
    ['Ask the customer', 'Send question', 'request_changes', 'Write your question.'],
  ])('%s needs a text, and says who reads it', async (open, submit, decision, missing) => {
    await show()
    const sent = saves()
    await press(open)
    await send(submit)
    const text = dialog().getByRole('textbox')
    expect(text).toHaveAccessibleDescription(new RegExp(missing))
    expect(text).toHaveAccessibleDescription(/customer/i)
    expect(sent).toHaveLength(0)

    await write('Not our equipment.')
    await send(submit)

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(sent.map(({ body }) => body)).toEqual([
      { decision, comment: 'Not our equipment.', expected_version: 5 },
    ])
  })

  it('keeps the text when another admin was faster', async () => {
    await show()
    answerPost('/reviews/:id/decision', () => {
      current = review({
        status: 'approved',
        allowed_actions: [],
        version: 6,
        decision: {
          decision_id: 'd1',
          decision: 'approve',
          comment: null,
          decided_by: 'Dana Boss',
          recorded_at: '2026-12-02T09:00:00Z',
        },
      })
      return refusal(409, 'REVIEW_NOT_PENDING', {}, 'This was decided already.')
    })
    await press('Reject')
    await write('Not our equipment.')
    await send('Reject')

    expect(await dialog().findByRole('alert')).toHaveTextContent('This was decided already.')
    expect(dialog().getByRole('textbox')).toHaveValue('Not our equipment.')
    expect(dialog().getByRole('button', { name: 'Reject' })).toBeDisabled()
    await send('Close')
    expect(region('Already decided')).toHaveTextContent('Dana Boss')
  })

  it('after an old version, the text goes out again with the new one and a new key', async () => {
    await show()
    const sent = answerPost('/reviews/:id/decision', ({ body }) => {
      if (body.expected_version === 5) {
        current = review({ version: 6 })
        return refusal(409, 'STALE_VERSION', { current_version: 6 })
      }
      return Response.json({})
    })
    await press('Ask the customer')
    await write('Which floor?')
    await send('Send question')
    expect(await dialog().findByRole('alert')).toHaveTextContent('Someone else changed this')
    await send('Send question')

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(sent.map(({ body }) => [body.expected_version, body.comment])).toEqual([
      [5, 'Which floor?'],
      [6, 'Which floor?'],
    ])
    expect(sent[0]!.key).not.toBe(sent[1]!.key)
  })

  it('reopened: shows the reason, the earlier work, and other words', async () => {
    await show({
      kind: 'reopen',
      reason: 'It drips again.',
      complaint: complaint({ priority: 'high', reopen_count: 2 }),
      customer_answers: [
        {
          question: 'Which floor?',
          answers: { details: 'The third.' },
          answered_by: 'Sam Lee',
          answered_at: '2026-12-01T10:00:00Z',
        },
      ],
      earlier_work: [
        {
          work_order_id: JOB_ID,
          display_reference: 'WO-3',
          technician_name: 'Amir Raza',
          completed_at: null,
          report: report(),
        },
      ],
    })

    expect(region('Why the customer opened it again')).toHaveTextContent('It drips again.')
    expect(region('Earlier work WO-3')).toHaveTextContent('Changed the seal.')
    expect(region('What the customer answered')).toHaveTextContent('Which floor?The third.')
    expect(region('The problem')).toHaveTextContent('PriorityHighReopened2 times')
    expect(decisions()).toEqual(['Work on it again', 'Leave it finished', 'Ask the customer'])
  })
})

describe('choosing a technician', () => {
  const CAROL = technician({
    technician_id: 'tech-2',
    name: 'Carol Diaz',
    matched_skills: [],
    reasons: ['missing_skill', 'expired_skill', 'region_not_covered', 'job_cap_reached'],
    missing_skills: ['PUMPS'],
    expired_skills: ['ELECTRICAL'],
    open_jobs: 2,
    max_active_jobs: 2,
  })
  const asks = (change: Partial<Review> = {}) =>
    show({
      type: 'assignment_review',
      kind: null,
      work_order_id: JOB_ID,
      allowed_actions: ['approve', 'reject'],
      technicians: { eligible: [technician()], not_eligible: [CAROL], warnings: [] },
      ...change,
    })

  it('shows who can and who cannot, with the reasons in plain words', async () => {
    await asks({
      technicians: {
        eligible: [technician()],
        not_eligible: [CAROL],
        warnings: ['no_required_skills', 'no_region'],
      },
    })

    const can = region('Who can do it, best fit first')
    expect(can).toHaveTextContent('Skills: Pumps (expert, valid until 1 Mar 2027)')
    expect(can).toHaveTextContent('Works in this region')
    expect(can).toHaveTextContent('Open jobs: 1 of 3')
    expect(can).toHaveTextContent('This job asks for no skill')
    expect(can).toHaveTextContent('The place of this job is not known')
    const cannot = within(region('Who cannot do it'))
    expect(cannot.getByText('Does not have this skill: Pumps.')).toBeInTheDocument()
    expect(cannot.getByText('The certificate has expired: Electrical.')).toBeInTheDocument()
    expect(cannot.getByText('Does not work in this region.')).toBeInTheDocument()
    expect(cannot.getByText('Has enough jobs already (2 of 2).')).toBeInTheDocument()
    expect(cannot.queryByRole('button')).not.toBeInTheDocument()
    expect(await screen.findByText('Pumps, HVAC (good to have)')).toBeInTheDocument()
    expect(decisions()).toEqual(['None of these'])
  })

  it('gives the job to the chosen person', async () => {
    await asks()
    const sent = saves('/reviews/:id/assignment-decision')
    await press('Choose Amir Raza')
    await write('Knows the building.')
    await send('Choose Amir Raza')

    expect(await screen.findByText('Amir Raza has the job.')).toBeInTheDocument()
    expect(sent[0]!.body).toEqual({
      decision: 'approve',
      technician_id: 'tech-1',
      comment: 'Knows the building.',
      expected_version: 5,
    })
    expect(sent[0]!.key).toBeTruthy()
  })

  it('says why the person became unavailable, and keeps the note', async () => {
    await asks()
    answerPost('/reviews/:id/assignment-decision', () => {
      const away = technician({ reasons: ['on_time_off'] })
      current = {
        ...current,
        allowed_actions: ['reject'],
        technicians: { eligible: [], not_eligible: [away], warnings: [] },
      }
      return refusal(409, 'TECHNICIAN_NOT_ELIGIBLE', {}, 'This technician cannot take the job.')
    })
    await press('Choose Amir Raza')
    await write('Knows the building.')
    await send('Choose Amir Raza')

    expect(await dialog().findByRole('alert')).toHaveTextContent('cannot take the job')
    expect(dialog().getByText('Amir Raza · Has time off.')).toBeInTheDocument()
    expect(dialog().getByRole('textbox')).toHaveValue('Knows the building.')
    expect(dialog().getByRole('button', { name: 'Choose Amir Raza' })).toBeDisabled()
    await send('Close')
    expect(region('Who can do it, best fit first')).toHaveTextContent(
      'Nobody can take this job now',
    )
  })

  it('nobody: says so, and can check again', async () => {
    await asks({
      allowed_actions: ['reject'],
      technicians: { eligible: [], not_eligible: [CAROL], warnings: [] },
    })
    expect(region('Who can do it, best fit first')).toHaveTextContent(
      'Nobody can take this job now',
    )
    expect(screen.queryByRole('button', { name: /^Choose/ })).not.toBeInTheDocument()
    expect(decisions()).toEqual(['Make a new list'])

    current = review({
      ...current,
      allowed_actions: ['approve', 'reject'],
      technicians: { eligible: [technician()], not_eligible: [CAROL], warnings: [] },
    })
    await press('Check again')

    await waitFor(() => expect(button('Choose Amir Raza')).toBeInTheDocument())
  })

  describe('the required skills', () => {
    const job = (change: Partial<WorkOrder> = {}) =>
      workOrder({
        status: 'created',
        assignment: null,
        assignment_history: [],
        allowed_actions: ['edit_required_skills'],
        ...change,
      })
    let order: WorkOrder

    beforeEach(() => {
      order = job()
      answerGet('/work-orders/:id', () => Response.json(order))
      answerGet('/admin/skills', () =>
        page([skill(), skill({ id: 'k2', code: 'HVAC', name: 'Heating' })]),
      )
    })

    it('can be changed only when the backend offers it', async () => {
      order = job({ allowed_actions: [] })
      await asks()
      await screen.findByText(/Pumps, HVAC/)
      expect(screen.queryByRole('button', { name: 'Edit required skills' })).toBeNull()
    })

    it('are saved, and the page gets the new list', async () => {
      const sent = answerPut('/work-orders/:id/required-skills', () => {
        order = job({ version: 9, required_skills: [] })
        current = review({
          ...current,
          technicians: { eligible: [], not_eligible: [CAROL], warnings: [] },
        })
        return Response.json({ work_order_id: JOB_ID, version: 9, skills: [] })
      })
      await asks()
      await userEvent.click(await screen.findByRole('button', { name: 'Edit required skills' }))
      await dialog().findByRole('button', { name: 'Heating: good to have' })
      await send('Heating: good to have')
      await send('Save')

      expect(await screen.findByText(/^The skills were saved/)).toBeInTheDocument()
      expect(sent[0]!.key).toBeTruthy()
      expect(sent[0]!.body).toEqual({
        expected_version: 8,
        skills: [{ skill_id: 'k1', requirement: 'required' }],
      })
      expect(await screen.findByText('Nobody can take this job now')).toBeInTheDocument()
    })

    it('shows the new state after a conflict, and keeps what was chosen', async () => {
      const sent = answerPut('/work-orders/:id/required-skills', ({ body }) => {
        if (body.expected_version !== 8)
          return Response.json({ work_order_id: JOB_ID, version: 10, skills: [] })
        order = job({
          version: 9,
          required_skills: [{ skill_id: 'k1', code: 'PUMPS', requirement: 'preferred' }],
        })
        return refusal(409, 'STALE_VERSION', { current_version: 9 })
      })
      await asks()
      await userEvent.click(await screen.findByRole('button', { name: 'Edit required skills' }))
      await dialog().findByRole('button', { name: 'Heating: good to have' })
      await send('Heating: good to have')
      await send('Save')

      const latest = await dialog().findByRole('region', { name: 'Saved now' })
      await waitFor(() => expect(latest).toHaveTextContent('Pumps: good to have'))
      expect(dialog().getByRole('button', { name: 'Heating: not needed' })).toBeInTheDocument()
      await send('Save')
      await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
      expect(sent.map(({ body }) => body.expected_version)).toEqual([8, 9])
    })

    it('says so when the job was given to somebody in the meantime', async () => {
      answerPut('/work-orders/:id/required-skills', () => {
        order = job({ status: 'assigned', version: 9, allowed_actions: ['release'] })
        return refusal(409, 'WORK_ORDER_STATE_CONFLICT')
      })
      await asks()
      await userEvent.click(await screen.findByRole('button', { name: 'Edit required skills' }))
      await dialog().findByRole('button', { name: 'Heating: good to have' })
      await send('Save')

      expect(await dialog().findByText(/This is not possible any more/)).toBeInTheDocument()
      expect(dialog().getByRole('button', { name: 'Save' })).toBeDisabled()
    })
  })

  it('ranks the people with the facts behind it, and shows the investigation', async () => {
    const BEN = technician({
      technician_id: 'tech-3',
      name: 'Ben Ali',
      rank: 2,
      rank_reasons: [
        { code: 'open_jobs', count: 0 },
        { code: 'free_now', count: null },
      ],
    })
    await asks({
      technicians: { eligible: [technician(), BEN], not_eligible: [], warnings: [] },
      investigation: investigation({
        status: 'completed',
        summary: 'The seal is probably worn.',
        confidence: 'medium',
        safety_cautions: [{ text: 'Close the water first.', sources: [source()] }],
        hypotheses: [{ text: 'A worn seal.', sources: [] }],
        searches: 2,
      }),
      attempt: { number: 2, of: 3 },
    })

    const can = within(region('Who can do it, best fit first'))
    const names = can.getAllByRole('heading', { level: 3 }).map((one) => one.textContent)
    expect(names).toEqual(['1. Amir Raza', '2. Ben Ali'])
    expect(can.getByText('Expert in 1 required skill')).toBeInTheDocument()
    expect(can.getByText('No open jobs · Working now')).toBeInTheDocument()

    const found = region('Investigation')
    expect(found).toHaveTextContent('Investigated')
    expect(found).toHaveTextContent('Medium confidence')
    expect(found).toHaveTextContent('The seal is probably worn.')
    expect(found).toHaveTextContent('SafetyClose the water first.')
    expect(found).toHaveTextContent('A worn seal. (no source)')
    expect(
      within(found).getByRole('link', { name: 'Pump P-1, Rev. A, pages 7 to 8' }),
    ).toHaveAttribute('href', '/admin/knowledge/d1/versions/v1/original?page=7')
    expect(region('Your decision')).toHaveTextContent('Attempt 2 of 3')
  })

  it('after three rejections the admin must choose, and cannot reject', async () => {
    await asks({
      allowed_actions: ['approve'],
      attempt: { number: 4, of: 3 },
      manual_selection: true,
      investigation: investigation(),
    })

    const yours = region('Your decision')
    expect(yours).toHaveTextContent('turned down 3 times. Choose a technician yourself')
    expect(yours).not.toHaveTextContent('Attempt')
    expect(decisions()).toEqual([])
    expect(button('Choose Amir Raza')).toBeInTheDocument()
    expect(region('Investigation')).toHaveTextContent('Facts only')
    expect(region('Investigation')).toHaveTextContent('Automatic investigation is off.')
  })

  it('none of these needs a reason', async () => {
    await asks()
    whole = complaint({ status: 'investigation_in_progress' })
    const sent = saves('/reviews/:id/assignment-decision')
    await press('None of these')
    await send('None of these')
    expect(dialog().getByRole('textbox')).toBeInvalid()
    await write('Wait for Carol.')
    await send('None of these')

    expect(await screen.findByText('The next step runs in the background')).toBeInTheDocument()
    expect(sent.map(({ body }) => body)).toEqual([
      { decision: 'reject', comment: 'Wait for Carol.', expected_version: 5 },
    ])
  })
})

describe('a report', () => {
  const REPORT: Partial<Review> = {
    type: 'report_review',
    kind: null,
    work_order_id: JOB_ID,
    allowed_actions: ['approve', 'request_changes'],
    report: report(),
    work_updates: [
      {
        update_id: 'u1',
        observation_type: 'measurement',
        description: 'Pressure',
        value: '2.50',
        unit: 'bar',
        observed_at: null,
        author_name: 'Amir Raza',
        created_at: '2026-12-01T10:00:00Z',
      },
    ],
  }

  it('accept: the complaint waits for the background until the customer is asked', async () => {
    await show(REPORT)
    expect(region('The report')).toHaveTextContent('ResultFixedWork doneChanged the seal.')
    expect(region('During the work')).toHaveTextContent('Measured: Pressure 2.50 bar')
    whole = complaint({ status: 'pending_report_review' })
    saves()
    await press('Accept the report')
    await send('Accept the report')
    expect(await screen.findByText('The next step runs in the background')).toBeInTheDocument()

    whole = complaint({ status: 'awaiting_customer_confirmation', version: 6 })
    expect(await screen.findByText('Waits for the customer')).toBeInTheDocument()
  })

  it('accept: the admin chooses what the customer reads, and reads it once more', async () => {
    const photo = savedFile({ by: 'technician', file_name: 'after.jpg', description: 'Dry now.' })
    answerGet('/files/:id/content', () => new Response(new Blob(['x'])))
    await show({
      ...REPORT,
      report: report({
        work_performed: ['Changed the seal.', 'Moved the boxes.'],
        observations: ['It is dry.', 'The room is dirty.'],
        technician_notes: 'The customer was rude.',
      }),
      shareable_files: [photo],
    })
    const customer = within(region('What the customer will see'))
    const box = (name: string | RegExp) => customer.getByRole('checkbox', { name })
    // At first, the work and the parts.
    expect(box('Changed the seal.')).toBeChecked()
    expect(box('Seal 12 mm')).toBeChecked()
    expect(box('It is dry.')).not.toBeChecked()
    expect(box(/after\.jpg/)).not.toBeChecked()
    expect(customer.queryByText('The customer was rude.')).not.toBeInTheDocument()

    await userEvent.click(box('Moved the boxes.'))
    // The last line of the work stays.
    expect(box('Changed the seal.')).toBeDisabled()
    await userEvent.click(box('It is dry.'))
    await userEvent.click(box(/after\.jpg/))
    await userEvent.click(box('Seal 12 mm'))
    await userEvent.click(box('Seal 12 mm'))
    const sent = saves()
    await press('Accept the report')
    expect(screen.getByRole('dialog')).toHaveTextContent(
      'The customer will read: 1 line of the work, 1 part, 1 thing that was seen, 1 photo or file.',
    )
    await send('Accept the report')

    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0]!.body).toEqual({
      decision: 'approve',
      comment: null,
      expected_version: 5,
      customer_report: {
        hidden_work: [1],
        hidden_parts: [],
        shown_observations: [0],
        file_ids: [photo.id],
      },
    })
    expect(
      screen.queryByRole('region', { name: 'What the customer will see' }),
    ).not.toBeInTheDocument()
  })

  it('sent back: nothing for the customer goes with it', async () => {
    await show(REPORT)
    const sent = saves()
    await press('Send it back')
    await write('Which parts?')
    await send('Send it back')
    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0]!.body).toEqual({
      decision: 'request_changes',
      comment: 'Which parts?',
      expected_version: 5,
    })
  })

  it('not fixed: cannot be accepted, but the job can go to somebody else', async () => {
    let job = workOrder()
    answerGet('/work-orders/:id', () => Response.json(job))
    await show({
      ...REPORT,
      allowed_actions: ['request_changes'],
      report: report({ outcome: 'not_fixed', outcome_explanation: 'The motor is broken.' }),
    })
    expect(region('The report')).toHaveTextContent('Not fixedWhyThe motor is broken.')
    expect(
      screen.queryByRole('region', { name: 'What the customer will see' }),
    ).not.toBeInTheDocument()
    await screen.findByRole('button', { name: 'Take the job from Amir Raza' })
    expect(decisions()).toEqual(['Send it back', 'Take the job from Amir Raza'])

    const sent = answerPost('/work-orders/:id/release', () => {
      job = workOrder({ assignment: null, allowed_actions: [], status: 'created' })
      whole = complaint({ status: 'investigation_in_progress' })
      current = {
        ...current,
        status: 'cancelled',
        allowed_actions: [],
        closed_reason: 'The technician was released.',
      }
      return Response.json(job)
    })
    await press('Take the job from Amir Raza')
    await write('Needs an electrician.')
    await send('Take the job away')

    expect(await screen.findByText(/^Amir Raza no longer has the job/)).toBeInTheDocument()
    expect(sent[0]!.body).toEqual({ reason: 'Needs an electrician.', expected_version: 8 })
    expect(region('Already decided')).toHaveTextContent('The technician was released.')
    expect(await screen.findByText('The next step runs in the background')).toBeInTheDocument()
  })
})

describe('a request to cancel', () => {
  const REQUEST: Partial<Review> = {
    type: 'cancellation_request',
    kind: null,
    reason: 'We bought a new one.',
    allowed_actions: ['approve', 'reject'],
  }

  it('shows the reason, and the answer goes to the customer', async () => {
    await show(REQUEST)
    expect(region('Why the customer wants to cancel')).toHaveTextContent('We bought a new one.')
    expect(decisions()).toEqual(['Cancel the complaint', 'Go on with the work'])
    const sent = saves()
    whole = complaint({ status: 'cancelled' })
    await press('Cancel the complaint')
    expect(dialog().getByRole('textbox')).toHaveAccessibleDescription('The customer can read this.')
    await send('Cancel the complaint')

    expect(await screen.findByText('FO-7 is cancelled.')).toBeInTheDocument()
    expect(sent[0]!.body.decision).toBe('approve')
    expect(await screen.findByText('Nobody works on this any more.')).toBeInTheDocument()
  })

  it('waits while a report has to be checked', async () => {
    whole = complaint({
      status: 'pending_report_review',
      pending_reviews: [
        { review_id: REVIEW_ID, type: 'cancellation_request' },
        { review_id: 'r-report', type: 'report_review' },
      ],
    })
    await show({ ...REQUEST, allowed_actions: [] })

    expect(decisions()).toEqual([])
    expect(await screen.findByRole('link', { name: 'Check the report' })).toHaveAttribute(
      'href',
      '/admin/reviews/r-report',
    )
  })
})

it('says that a review does not exist', async () => {
  answerGet('/reviews/:id', () => refusal(404, 'NOT_FOUND'))
  openAsAdmin(`/admin/reviews/${REVIEW_ID}`)
  expect(await screen.findByText('This was not found')).toBeInTheDocument()
})

it('links to the whole complaint', async () => {
  whole = complaint({ work_orders: [], status: 'pending_admin_review' })
  answerGet('/work-orders/:id', () => Response.json(workOrder({ assignment: assigned() })))
  await show()
  expect(screen.getByRole('link', { name: 'Everything about FO-7' })).toHaveAttribute(
    'href',
    `/admin/complaints/${ID}`,
  )
})
