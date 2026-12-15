import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { asset, complaint, emptyLists, heading, ID, OLD_ID, openAs, similar } from '@/test/customer'
import { answerGet, answerPost, page, refusal } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

const NEW = '/customer/complaints/new'
const PUMP = /^Water pump/
const UNLISTED = /^My equipment is not on the list/
const DIFFERENT = 'No, it’s a different problem'

beforeEach(() => {
  emptyLists()
  answerGet('/me/assets', () =>
    page([asset(), asset({ id: 'asset-2', type_name: 'Generator', reference: 'GEN-1' })]),
  )
  const old = complaint({
    complaint_id: OLD_ID,
    display_reference: 'FO-2',
    status: 'completed',
    version: 9,
    allowed_actions: ['reopen'],
  })
  answerGet('/complaints/:id', ({ url }) => Response.json(url.includes(OLD_ID) ? old : complaint()))
  offer()
})

const radio = (name: RegExp) => screen.findByRole('radio', { name })
const description = () => screen.getByRole('textbox', { name: 'What is wrong?' })
const describeIt = (text: string) => userEvent.type(description(), text)
const press = (name: string) => userEvent.click(screen.getByRole('button', { name }))
const sendReport = () => press('Send report')
const created = () =>
  Response.json(
    { complaint_id: ID, display_reference: 'FO-7', status: 'pending_admin_review' },
    { status: 201 },
  )
function offer(...items: ReturnType<typeof similar>[]) {
  answerGet('/complaints/similar', () => Response.json({ items }))
}
const PANEL = { name: 'Is it one of these?' }
const isItOne = () => screen.findByRole('region', PANEL)
const noPanel = () => expect(screen.queryByRole('region', PANEL)).not.toBeInTheDocument()

describe('the form', () => {
  it('sends everything, and opens the new complaint', async () => {
    const sent = answerPost('/complaints', created)
    openAs(NEW)
    await userEvent.click(await radio(PUMP))
    await describeIt('It drips.')
    await userEvent.click(await radio(/^Safety risk/))
    await userEvent.type(screen.getByRole('textbox', { name: /Error code/ }), ' E42 ')
    await sendReport()

    await heading('FO-7')
    expect(screen.getByText('Your report was sent as FO-7.')).toBeInTheDocument()
    expect(sent).toHaveLength(1)
    expect(sent[0]!.key).toBeTruthy()
    expect(sent[0]!.body).toEqual({
      asset_id: 'asset-1',
      customer_account_id: null,
      description: 'It drips.',
      severity: 'safety_risk',
      symptoms: { error_code: 'E42' },
      confirm_not_duplicate: false,
      follow_up_of_complaint_id: null,
    })
  })

  it('names what is missing and goes to the first one', async () => {
    const sent = answerPost('/complaints', created)
    openAs(NEW)
    await radio(PUMP)
    await sendReport()

    expect(await screen.findByText(/^Choose the equipment/)).toBeInTheDocument()
    expect(description()).toHaveAccessibleDescription(/Describe what is wrong\./)
    expect(await radio(UNLISTED)).toHaveFocus()
    expect(sent).toHaveLength(0)
  })

  it('searches the equipment, and keeps what was chosen on the screen', async () => {
    const asked = answerGet('/me/assets', ({ url }) => page(url.includes('q=') ? [] : [asset()]))
    openAs(NEW)
    await userEvent.click(await radio(PUMP))
    await userEvent.type(screen.getByRole('searchbox'), 'boiler')

    expect(await screen.findByText('Nothing was found for “boiler”.')).toBeInTheDocument()
    expect(await radio(PUMP)).toBeChecked()
    expect(await radio(UNLISTED)).toBeInTheDocument()
    expect(asked).toHaveLength(2)
  })

  it('works when the equipment cannot be loaded', async () => {
    answerGet('/me/assets', () => refusal(403, 'PERMISSION_DENIED', {}, 'Not for you.'))
    const sent = answerPost('/complaints', created)
    openAs(NEW)
    expect(await screen.findByRole('alert')).toHaveTextContent('Not for you.')
    await userEvent.click(await radio(UNLISTED))
    await describeIt('The old boiler is cold.')
    await sendReport()

    await heading('FO-7')
    expect(sent[0]!.body).toMatchObject({ asset_id: null, customer_account_id: null })
  })

  it('asks for the account only without equipment and with several accounts', async () => {
    const sent = answerPost('/complaints', created)
    openAs(NEW, {
      accounts: [
        { id: 'a1', name: 'Green Hotel' },
        { id: 'a2', name: 'City Clinic' },
      ],
    })
    await userEvent.click(await radio(PUMP))
    expect(screen.queryByRole('group', { name: 'Who is this for?' })).not.toBeInTheDocument()
    await userEvent.click(await radio(UNLISTED))
    await describeIt('The old boiler is cold.')
    await sendReport()
    expect(await screen.findByText('Choose who this is for.')).toBeInTheDocument()
    await userEvent.click(await radio(/City Clinic/))
    await sendReport()

    await heading('FO-7')
    expect(sent.map(({ body }) => body.customer_account_id)).toEqual(['a2'])
  })

  it('shows problems from the server beside the right fields', async () => {
    answerPost('/complaints', () =>
      refusal(422, 'VALIDATION_FAILED', {
        fields: [
          { field: 'asset_id', problem: 'This asset is no longer in use.' },
          { field: 'symptoms.error_code.str', problem: 'This is not a code.' },
        ],
      }),
    )
    openAs(NEW)
    await userEvent.click(await radio(PUMP))
    await describeIt('It drips.')
    await sendReport()

    expect(await screen.findByText('This asset is no longer in use.')).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: /Error code/ })).toHaveAccessibleDescription(
      /This is not a code\./,
    )
    expect(description()).toHaveValue('It drips.')
  })
})

describe('a problem that may be known already', () => {
  it('is shown before sending, and a note goes to the old one with the typed text', async () => {
    offer(similar())
    const reports = answerPost('/complaints', created)
    const notes = answerPost('/complaints/:id/notes', () => Response.json({}, { status: 201 }))
    openAs(NEW)
    await heading('Report a problem')
    await describeIt('It drips.')
    await userEvent.click(await radio(PUMP))
    expect(await isItOne()).toHaveTextContent('The pump is loud.')

    await press('Add details to FO-2')
    const dialog = within(screen.getByRole('dialog'))
    expect(dialog.getByRole('textbox')).toHaveValue('It drips.')
    await userEvent.click(dialog.getByRole('button', { name: 'Add details' }))

    await heading('FO-2')
    expect(notes.map(({ body }) => body)).toEqual([{ body: 'It drips.', evidence_ids: [] }])
    // The form around the dialog was not sent with it.
    expect(reports).toHaveLength(0)
  })

  it('reopens the old one with its own version', async () => {
    offer(
      similar({
        status: 'completed',
        match_reason: 'recently_completed_same_asset',
        allowed_actions: ['reopen'],
      }),
    )
    const sent = answerPost('/complaints/:id/reopen', () =>
      Response.json({ status: 'pending_admin_review', review_id: 'r1' }),
    )
    openAs(NEW)
    await userEvent.click(await radio(PUMP))
    await describeIt('It drips again.')
    await isItOne()

    await press('Reopen FO-2')
    const dialog = within(await screen.findByRole('dialog'))
    await userEvent.click(dialog.getByRole('button', { name: 'Reopen' }))

    await heading('FO-2')
    expect(sent.map(({ body }) => body)).toEqual([
      { reason: 'It drips again.', expected_version: 9, evidence_ids: [] },
    ])
  })

  it('follows up one that cannot be reopened', async () => {
    offer(
      similar({
        status: 'completed',
        match_reason: 'recently_completed_same_asset',
        allowed_actions: ['report_again'],
      }),
    )
    const sent = answerPost('/complaints', created)
    openAs(NEW)
    await userEvent.click(await radio(PUMP))
    await describeIt('It drips again.')
    await isItOne()

    await press('Follow up FO-2')
    expect(screen.getByText(/This goes on with/)).toHaveTextContent('FO-2')
    noPanel()
    await sendReport()

    await heading('FO-7')
    expect(sent[0]!.body).toMatchObject({
      follow_up_of_complaint_id: OLD_ID,
      confirm_not_duplicate: false,
    })
  })

  it('can be called a different problem before sending', async () => {
    offer(similar())
    const sent = answerPost('/complaints', created)
    openAs(NEW)
    await userEvent.click(await radio(PUMP))
    await describeIt('It drips.')
    await isItOne()
    await press(DIFFERENT)
    expect(sent).toHaveLength(0)
    await sendReport()

    await heading('FO-7')
    expect(sent.map(({ body }) => body.confirm_not_duplicate)).toEqual([true])
  })

  it('when the server refuses, nothing is lost, and "anyway" is a new action', async () => {
    const sent = answerPost('/complaints', ({ body }) => {
      if (body.confirm_not_duplicate) return created()
      // A colleague reported it a moment ago.
      offer(similar())
      return refusal(409, 'POSSIBLE_DUPLICATE', { candidates: [similar()] })
    })
    openAs(NEW)
    await userEvent.click(await radio(PUMP))
    await describeIt('It drips.')
    await sendReport()

    const panel = await isItOne()
    expect(panel).toHaveTextContent('Nothing was sent yet')
    await waitFor(() => expect(panel).toHaveFocus())
    expect(description()).toHaveValue('It drips.')
    await press('No, report it anyway')

    await heading('FO-7')
    expect(sent.map(({ body }) => body.confirm_not_duplicate)).toEqual([false, true])
    expect(sent[0]!.key).not.toBe(sent[1]!.key)
  })

  it('asks again for other equipment', async () => {
    offer(similar())
    openAs(NEW)
    await userEvent.click(await radio(PUMP))
    await isItOne()
    await press(DIFFERENT)
    noPanel()

    await userEvent.click(await radio(/^Generator/))

    expect(await isItOne()).toBeInTheDocument()
  })

  it('keeps the typed note when the old one was finished in the meantime', async () => {
    offer(similar())
    answerPost('/complaints/:id/notes', () => {
      offer()
      return refusal(409, 'COMPLAINT_STATE_CONFLICT', {}, 'It is finished.')
    })
    openAs(NEW)
    await userEvent.click(await radio(PUMP))
    await describeIt('It drips.')
    await isItOne()
    await press('Add details to FO-2')
    const dialog = within(screen.getByRole('dialog'))
    await userEvent.click(dialog.getByRole('button', { name: 'Add details' }))

    expect(await dialog.findByRole('alert')).toHaveTextContent('It is finished.')
    expect(dialog.getByRole('textbox')).toHaveValue('It drips.')
    expect(dialog.getByRole('button', { name: 'Add details' })).toBeDisabled()
    await userEvent.click(dialog.getByRole('button', { name: 'Close' }))
    await waitFor(() => expect(description()).toHaveValue('It drips.'))
  })
})

describe('reporting a finished complaint again', () => {
  it('starts with the same equipment and links the two', async () => {
    const sent = answerPost('/complaints', created)
    openAs(`${NEW}?follow_up=${OLD_ID}`)

    expect(await radio(PUMP)).toBeChecked()
    expect(screen.getByText(/This goes on with/)).toHaveTextContent('FO-2')
    await describeIt('It drips again.')
    await sendReport()

    await heading('FO-7')
    expect(sent[0]!.body).toMatchObject({
      asset_id: 'asset-1',
      follow_up_of_complaint_id: OLD_ID,
    })
  })
})
