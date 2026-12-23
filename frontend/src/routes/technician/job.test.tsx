import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { WorkOrder } from '@/features/work-orders/queries'
import { blocker, investigation, JOB_ID, report } from '@/test/admin'
import { complaint, heading } from '@/test/customer'
import { answerGet, answerPost, refusal } from '@/test/server'
import {
  correction,
  emptyTechnician,
  job,
  missingDetails,
  openAsTechnician,
} from '@/test/technician'

vi.mock('@clerk/react', () => import('@/test/clerk'))

/** What the server has now. Null: the job was taken away. */
let current: WorkOrder | null

beforeEach(() => {
  emptyTechnician()
  answerGet('/work-orders/:id', () =>
    current ? Response.json(current) : refusal(404, 'NOT_FOUND'),
  )
})

/** What the server makes of the reports. */
const startOf = (last = report()): WorkOrder['report_start'] => ({
  outcome: last.outcome,
  outcome_explanation: last.outcome_explanation,
  work_performed: last.work_performed,
  observations: last.observations,
  parts_used: last.parts_used,
  technician_notes: last.technician_notes,
  missing_fields: [],
})

async function show(change: Partial<WorkOrder> = {}) {
  current = job(change)
  openAsTechnician(`/technician/jobs/${JOB_ID}`)
  await heading('Job WO-3')
}

const press = (name: string) => userEvent.click(screen.getByRole('button', { name }))
const dialog = () => within(screen.getByRole('dialog'))
const send = (name: string) => userEvent.click(dialog().getByRole('button', { name }))
const box = (name: string | RegExp) => dialog().getByRole('textbox', { name })
const choose = (name: string) => userEvent.click(dialog().getByRole('radio', { name }))
const dialogIsGone = () =>
  waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
const actions = () =>
  within(screen.getByRole('main'))
    .queryAllByRole('button')
    .map((button) => button.textContent)

describe('what the page shows', () => {
  it('shows what was found before the visit, as advice', async () => {
    await show({
      investigation: investigation({
        status: 'completed',
        summary: 'Probably the seal.',
        safety_cautions: [{ text: 'Switch the pump off first.', evidence_ids: [] }],
        confidence: 'low',
      }),
    })
    const found = screen.getByRole('region', { name: 'Investigation' })
    expect(found).toHaveTextContent('It can be wrong: check it on site.')
    expect(found).toHaveTextContent('Switch the pump off first.')
    expect(found).toHaveTextContent('Low confidence')
  })

  it('leaves out an investigation without findings', async () => {
    await show({ investigation: investigation() })
    expect(screen.queryByRole('region', { name: 'Investigation' })).not.toBeInTheDocument()
  })

  it('has the problem, the place, the priority, and what was done so far', async () => {
    await show({
      instructions: 'Ring at the back door.',
      complaint: complaint({
        priority: 'high',
        notes: [
          {
            note_id: 'n1',
            body: 'It got worse.',
            author_name: 'Sam Lee',
            created_at: '2026-12-01',
          },
        ],
      }),
      reports: [report(), report({ submission_id: 's2', version: 2, parts_used: ['Seal 14 mm'] })],
    })

    expect(screen.getByRole('link', { name: 'My jobs' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('region', { name: 'Instructions' })).toHaveTextContent('back door')
    expect(screen.getByRole('region', { name: 'The problem' })).toHaveTextContent('PriorityHigh')
    expect(screen.getByRole('region', { name: 'The problem' })).toHaveTextContent('Cellar')
    expect(screen.getByRole('region', { name: 'Added details' })).toHaveTextContent('worse')
    const versions = within(screen.getByRole('region', { name: 'What was reported' }))
    expect(versions.getAllByRole('heading', { level: 3 }).map((one) => one.textContent)).toEqual([
      'Report, version 2',
      'Report, version 1',
    ])
    expect(actions()).toEqual(['Finish and report', 'Add an update', 'Add a part'])
  })

  it.each([
    ['pending_report_review', 'Our team checks the report.'],
    ['completed', 'This job is done.'],
  ] as const)('offers nothing when the job is %s', async (status, text) => {
    await show({ status, allowed_actions: [] })

    expect(screen.getByText(new RegExp(text))).toBeInTheDocument()
    expect(actions()).toEqual([])
  })

  it('offers only the work, also to a person who is an admin too', async () => {
    await show({ allowed_actions: ['release'], status: 'assigned' })
    expect(actions()).toEqual([])
  })

  it('says that a job is not theirs', async () => {
    current = null
    openAsTechnician(`/technician/jobs/${JOB_ID}`)

    expect(await screen.findByText('This is not one of your jobs')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Go to my jobs' })).toHaveAttribute(
      'href',
      '/technician',
    )
  })
})

describe('starting', () => {
  it('sends the version, and shows what comes next', async () => {
    await show({ status: 'assigned', allowed_actions: ['start'] })
    expect(actions()).toEqual(['Start the work'])
    const sent = answerPost('/work-orders/:id/start', () => {
      current = job({ version: 9 })
      return Response.json(current)
    })
    await press('Start the work')

    expect(await screen.findByText('The work has started.')).toBeInTheDocument()
    expect(sent[0]!.body).toEqual({ expected_version: 8 })
    expect(sent[0]!.key).toBeTruthy()
    expect(actions()).toEqual(['Finish and report', 'Add an update', 'Add a part'])
    expect(screen.getByRole('main')).toHaveFocus()
  })

  it('uses the same key after a lost connection, and says when it is too late', async () => {
    await show({ status: 'assigned', allowed_actions: ['start'] })
    let works = false
    const sent = answerPost('/work-orders/:id/start', () => {
      if (!works) return Response.error()
      current = null
      return refusal(404, 'NOT_FOUND', {}, 'It was not found.')
    })
    await press('Start the work')
    expect(
      await screen.findByText(/could not be reached/, {}, { timeout: 10_000 }),
    ).toBeInTheDocument()
    works = true
    await press('Start the work')

    expect(await screen.findByText('It was not found.')).toBeInTheDocument()
    expect(screen.getByText('This is not one of your jobs')).toBeInTheDocument()
    expect(new Set(sent.map(({ key }) => key)).size).toBe(1)
  })
})

describe('an update', () => {
  it('is an observation first, and needs a text', async () => {
    await show()
    const sent = answerPost('/work-orders/:id/observations', () =>
      Response.json({}, { status: 201 }),
    )
    await press('Add an update')
    await send('Save update')
    expect(box('Describe it')).toHaveAccessibleDescription('Write something first.')
    await userEvent.type(box('Describe it'), 'The seal is torn.')
    await send('Save update')

    expect(await screen.findByText('Your update was saved.')).toBeInTheDocument()
    expect(sent.map(({ body }) => body)).toEqual([
      { observation_type: 'observation', description: 'The seal is torn.' },
    ])
  })

  it('a measurement needs a number and a unit, and keeps every digit', async () => {
    await show()
    const sent = answerPost('/work-orders/:id/observations', () =>
      Response.json({}, { status: 201 }),
    )
    await press('Add an update')
    await choose('A measurement')
    await userEvent.type(box('What did you measure?'), 'Pressure')
    await userEvent.type(box('Value'), 'high')
    await send('Save update')
    expect(box('Value')).toHaveAccessibleDescription(/Write a number/)
    expect(box('Unit')).toHaveAccessibleDescription(/Write the unit/)
    expect(sent).toHaveLength(0)

    await userEvent.clear(box('Value'))
    await userEvent.type(box('Value'), '2,50')
    await userEvent.type(box('Unit'), 'bar')
    await send('Save update')

    await dialogIsGone()
    expect(sent[0]!.body).toEqual({
      observation_type: 'measurement',
      description: 'Pressure',
      value: '2.50',
      unit: 'bar',
    })
  })

  it('keeps the text when the job was taken away in the meantime', async () => {
    await show()
    answerPost('/work-orders/:id/observations', () => {
      current = null
      return refusal(404, 'NOT_FOUND', {}, 'It was not found.')
    })
    await press('Add an update')
    await userEvent.type(box('Describe it'), 'The seal is torn.')
    await send('Save update')

    expect(await dialog().findByRole('alert')).toHaveTextContent('It was not found.')
    expect(box('Describe it')).toHaveValue('The seal is torn.')
    expect(dialog().getByRole('button', { name: 'Save update' })).toBeDisabled()
    expect(screen.queryByText('Water is leaking.')).not.toBeInTheDocument()
    await send('Close')
    expect(screen.getByText('This is not one of your jobs')).toBeInTheDocument()
  })
})

describe('a part', () => {
  it('is saved in the words of the technician', async () => {
    await show()
    const sent = answerPost('/work-orders/:id/observations', () =>
      Response.json({}, { status: 201 }),
    )
    await press('Add a part')
    await send('Save part')
    expect(box('Which part did you use?')).toHaveAccessibleDescription(/Write which part/)
    await userEvent.type(box('Which part did you use?'), ' Seal 12 mm ')
    await send('Save part')

    expect(await screen.findByText('The part was saved.')).toBeInTheDocument()
    expect(sent.map(({ body }) => body)).toEqual([
      { observation_type: 'part_used', description: 'Seal 12 mm' },
    ])
  })
})

describe('when the technician cannot go on', () => {
  it('needs a reason and a text, also before the work has started', async () => {
    await show({ status: 'assigned', allowed_actions: ['start', 'report_blocker'] })
    expect(actions()).toEqual(['Start the work', 'I cannot go on'])
    const sent = answerPost('/work-orders/:id/blockers', () => {
      current = job({
        status: 'assigned',
        allowed_actions: ['start', 'end_blocker'],
        blocker: blocker(),
      })
      return Response.json(blocker(), { status: 201 })
    })
    await press('I cannot go on')
    await send('Tell our team')
    expect(dialog().getByText('Choose an answer.')).toBeInTheDocument()
    expect(box('Describe it')).toHaveAccessibleDescription(/Write what is in the way/)
    await choose('A part is missing')
    await userEvent.type(box('Describe it'), 'The new seal is not here.')
    await send('Tell our team')

    const card = await screen.findByRole('region', { name: 'You cannot go on' })
    expect(card).toHaveTextContent('A part is missing: The new seal is not here.')
    expect(sent).toHaveLength(1)
    expect(sent[0]!.key).toBeTruthy()
    expect(sent[0]!.body).toEqual({
      reason: 'part_missing',
      description: 'The new seal is not here.',
    })
    expect(actions()).toEqual(['Start the work', 'I can go on'])
  })

  it('ends the one that is shown', async () => {
    await show({ blocker: blocker(), allowed_actions: ['end_blocker'] })
    const sent = answerPost('/work-orders/:id/blockers/b1/end', () => {
      current = job({
        allowed_actions: ['report_blocker'],
        earlier_blockers: [blocker({ ended_at: '2026-12-02', ended_how: 'by_technician' })],
      })
      return Response.json(blocker())
    })
    await press('I can go on')

    expect(await screen.findByRole('region', { name: 'Could not go on before' })).toHaveTextContent(
      'the technician could go on',
    )
    expect(sent).toHaveLength(1)
    expect(actions()).toEqual(['I cannot go on'])
  })

  it('says when it has ended already', async () => {
    await show({ blocker: blocker(), allowed_actions: ['end_blocker'] })
    answerPost('/work-orders/:id/blockers/b1/end', () => {
      current = job()
      return refusal(409, 'BLOCKER_NOT_OPEN', {}, 'This has ended already.')
    })
    await press('I can go on')
    expect(await screen.findByText('This has ended already.')).toBeInTheDocument()
  })
})

describe('the report', () => {
  it('starts with what was written down during the work', async () => {
    await show({
      report_start: {
        ...startOf()!,
        outcome: null,
        work_performed: ['Changed the seal.'],
        observations: ['Outlet: 2.50 bar', 'It is dry.'],
        parts_used: ['Seal 12 mm'],
      },
    })
    const sent = answerPost('/work-orders/:id/completion', () => Response.json({}))
    await press('Finish and report')
    expect(dialog().getByText(/It starts with what is there already/)).toBeInTheDocument()
    expect(box('What did you see?')).toHaveValue('Outlet: 2.50 bar\nIt is dry.')
    expect(box(/Which parts/)).toHaveValue('Seal 12 mm')
    // Nobody says for the technician that it is fixed.
    for (const choice of dialog().getAllByRole('radio')) expect(choice).not.toBeChecked()
    await choose('Yes, it is fixed')
    await send('Send report')

    await dialogIsGone()
    expect(sent[0]!.body).toMatchObject({
      outcome: 'fixed',
      work_performed: ['Changed the seal.'],
      observations: ['Outlet: 2.50 bar', 'It is dry.'],
      parts_used: ['Seal 12 mm'],
    })
  })

  it('names everything that is missing, and sends one entry for each line', async () => {
    await show()
    const sent = answerPost('/work-orders/:id/completion', () => {
      current = job({ status: 'pending_report_review', allowed_actions: [], reports: [report()] })
      return Response.json({})
    })
    await press('Finish and report')
    await send('Send report')
    expect(dialog().getByText('Choose an answer.')).toBeInTheDocument()
    expect(dialog().getByText('Write what you did.')).toBeInTheDocument()
    expect(dialog().getByText('Write what you saw.')).toBeInTheDocument()

    await choose('No, not fixed')
    await send('Send report')
    expect(box('Why is it not fixed?')).toHaveAccessibleDescription(/Write why it is not fixed/)
    await userEvent.type(box('Why is it not fixed?'), 'The motor is broken.')
    await userEvent.type(box('What did you do?'), 'Cleaned it.\n\n Changed the seal. ')
    await userEvent.type(box('What did you see?'), 'It still leaks.')
    await send('Send report')

    expect(await screen.findByText('Your report was sent. Our team checks it.')).toBeInTheDocument()
    expect(sent).toHaveLength(1)
    expect(sent[0]!.key).toBeTruthy()
    expect(sent[0]!.body).toEqual({
      outcome: 'not_fixed',
      outcome_explanation: 'The motor is broken.',
      work_performed: ['Cleaned it.', 'Changed the seal.'],
      observations: ['It still leaks.'],
      parts_used: [],
      technician_notes: null,
      expected_version: 8,
      evidence_ids: [],
    })
    expect(screen.getByText(/Our team checks the report/)).toBeInTheDocument()
  })

  it('does not send an explanation that no longer fits', async () => {
    await show()
    const sent = answerPost('/work-orders/:id/completion', () => Response.json({}))
    await press('Finish and report')
    await choose('No, not fixed')
    await userEvent.type(box('Why is it not fixed?'), 'No idea.')
    await choose('Yes, it is fixed')
    await userEvent.type(box('What did you do?'), 'Cleaned it.')
    await userEvent.type(box('What did you see?'), 'It is dry.')
    await send('Send report')

    await dialogIsGone()
    expect(sent[0]!.body).toMatchObject({ outcome: 'fixed', outcome_explanation: null })
  })

  it('came back: starts with the last report, and a wrong part can be removed', async () => {
    await show({
      information_requests: [correction()],
      reports: [report()],
      report_start: startOf(),
    })
    const waiting = within(screen.getByRole('region', { name: 'Your report came back' }))
    expect(waiting.getByText('Which seal did you use?')).toBeInTheDocument()
    const sent = answerPost('/work-orders/:id/completion', () => Response.json({}))
    await press('Change the report')
    expect(dialog().getByText('Which seal did you use?')).toBeInTheDocument()
    expect(dialog().getByRole('radio', { name: 'Yes, it is fixed' })).toBeChecked()
    expect(box('What did you do?')).toHaveValue('Changed the seal.')
    await userEvent.type(box('What did you see?'), 'It is dry.')
    await userEvent.clear(box(/Which parts did you use/))
    await send('Send report')

    await dialogIsGone()
    expect(sent[0]!.body).toMatchObject({
      work_performed: ['Changed the seal.'],
      observations: ['It is dry.'],
      parts_used: [],
    })
  })

  it('after an old version, it goes out again with the new one and a new key', async () => {
    const last = report({ observations: ['It is dry.'] })
    await show({ reports: [last], report_start: startOf(last) })
    const sent = answerPost('/work-orders/:id/completion', ({ body }) => {
      if (body.expected_version === 8) {
        current = job({ version: 9 })
        return refusal(409, 'STALE_VERSION', { current_version: 9 })
      }
      return Response.json({})
    })
    await press('Finish and report')
    await userEvent.type(box(/Anything else/), 'Come back in May.')
    await send('Send report')
    expect(await dialog().findByRole('alert')).toHaveTextContent('Someone else changed this')
    expect(box(/Anything else/)).toHaveValue('Come back in May.')
    await send('Send report')

    await dialogIsGone()
    expect(sent.map(({ body }) => body.expected_version)).toEqual([8, 9])
    expect(sent[1]!.body.technician_notes).toBe('Come back in May.')
    expect(sent[0]!.key).not.toBe(sent[1]!.key)
  })

  it('keeps everything when the job was cancelled in the meantime', async () => {
    const last = report({ observations: ['It is dry.'] })
    await show({ reports: [last], report_start: startOf(last) })
    answerPost('/work-orders/:id/completion', () => {
      current = null
      return refusal(409, 'WORK_ORDER_STATE_CONFLICT', {}, 'The job was cancelled.')
    })
    await press('Finish and report')
    await userEvent.type(box(/Anything else/), 'Come back in May.')
    await send('Send report')

    expect(await dialog().findByRole('alert')).toHaveTextContent('The job was cancelled.')
    expect(box(/Anything else/)).toHaveValue('Come back in May.')
    expect(dialog().getByRole('button', { name: 'Send report' })).toBeDisabled()
  })

  it('shows a refusal beside its field', async () => {
    const last = report({ observations: ['It is dry.'] })
    await show({ reports: [last], report_start: startOf(last) })
    answerPost('/work-orders/:id/completion', () =>
      refusal(422, 'VALIDATION_FAILED', {
        fields: [{ field: 'parts_used.0', problem: 'This part is not known.' }],
      }),
    )
    await press('Finish and report')
    await send('Send report')

    await waitFor(() =>
      expect(box(/Which parts/)).toHaveAccessibleDescription(/This part is not known/),
    )
    expect(box(/Which parts/)).toHaveFocus()
  })
})

describe('missing details', () => {
  const asks = () =>
    show({
      status: 'awaiting_completion_details',
      information_requests: [missingDetails()],
      reports: [report({ outcome: null, missing_fields: ['outcome'] })],
    })

  it('asks only for what is missing', async () => {
    await asks()
    const sent = answerPost('/information-requests/:id/responses', ({ body }) => {
      const answers = body.answers as Record<string, string>
      if (answers.outcome === 'not_fixed' && !answers.outcome_explanation) {
        return refusal(422, 'MISSING_FIELDS', {
          missing_fields: ['outcome_explanation'],
          fields: [{ field: 'outcome_explanation', problem: 'This is required.' }],
        })
      }
      current = job({ status: 'pending_report_review', allowed_actions: [] })
      return Response.json({})
    })
    await press('Add what is missing')
    expect(dialog().getAllByRole('radio')).toHaveLength(2)
    await send('Send answer')
    expect(await dialog().findByText('This is required.')).toBeInTheDocument()
    expect(sent).toHaveLength(0)
    await choose('Not fixed')
    await send('Send answer')
    await waitFor(() => expect(box(/Why is it not fixed/)).toHaveAccessibleDescription(/required/))
    await userEvent.type(box(/Why is it not fixed/), 'The motor is broken.')
    await send('Send answer')

    expect(await screen.findByText('Your report was sent. Our team checks it.')).toBeInTheDocument()
    expect(sent.at(-1)!.body).toEqual({
      answers: { outcome: 'not_fixed', outcome_explanation: 'The motor is broken.' },
      evidence_ids: [],
    })
    expect(sent[0]!.key).not.toBe(sent[1]!.key)
  })

  it('keeps the answer when the question was withdrawn', async () => {
    await asks()
    answerPost('/information-requests/:id/responses', () => {
      current = job({ status: 'awaiting_completion_details', reports: [report()] })
      return refusal(409, 'INFORMATION_REQUEST_NOT_OPEN', {}, 'This question is closed.')
    })
    await press('Add what is missing')
    await choose('Fixed')
    await send('Send answer')

    expect(await dialog().findByRole('alert')).toHaveTextContent('This question is closed.')
    expect(dialog().getByRole('radio', { name: 'Fixed' })).toBeChecked()
    expect(dialog().getByRole('button', { name: 'Send answer' })).toBeDisabled()
    await send('Close')
    // The report can still be completed without the question.
    expect(actions()).toEqual(['Complete the report', 'Add an update', 'Add a part'])
  })

  it('a question to a customer is not answered here', async () => {
    await show({
      information_requests: [correction({ kind: 'complaint_clarification' })],
    })
    expect(actions()).toEqual(['Finish and report', 'Add an update', 'Add a part'])
  })
})
