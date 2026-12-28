import { expect, test, type Page } from '@playwright/test'
import { Others } from './others'
import { expectAccessible, expectNoSidewaysScroll, signInAs } from './people'

/** Every screen of the customer, as one person on a phone and on a desktop. */

async function expectGood(page: Page) {
  await expectAccessible(page)
  await expectNoSidewaysScroll(page)
}

const title = (page: Page, name: string | RegExp) => page.getByRole('heading', { level: 1, name })
const complaintId = (page: Page) => new URL(page.url()).pathname.split('/').at(-1)!

async function openComplaint(page: Page, id: string) {
  await signInAs(page, 'Farah Malik')
  await expect(title(page, 'Home')).toBeVisible()
  await page.goto(`/customer/complaints/${id}`)
  await expect(title(page, /^FO-/)).toBeVisible()
}

test('reports a problem, answers a question, and says that it is fixed', async ({
  page,
  request,
}) => {
  const others = new Others(request)
  await signInAs(page, 'Farah Malik')
  await page.getByRole('link', { name: 'Report a problem' }).click()
  await expect(title(page, 'Report a problem')).toBeVisible()
  await expect(page.getByRole('radio', { name: /^Water pump/ })).toBeVisible()
  await expectGood(page)

  // Without an answer, the form says what is missing.
  await page.getByRole('button', { name: 'Send report' }).click()
  await expect(page.getByText('Describe what is wrong.')).toBeVisible()
  await expectGood(page)

  await page.getByRole('radio', { name: /^My equipment is not on the list/ }).check()
  await page.getByRole('textbox', { name: 'What is wrong?' }).fill('The ice machine is loud.')
  await page.getByRole('radio', { name: /^Partly working/ }).check()
  await page.getByRole('textbox', { name: /Error code/ }).fill('E42')
  await page.getByRole('button', { name: 'Send report' }).click()

  await expect(title(page, /^FO-/)).toBeVisible()
  const reference = await title(page, /^FO-/).innerText()
  const id = complaintId(page)
  await expect(page.getByText(`Your report was sent as ${reference}.`)).toBeVisible()
  await expect(page.getByText('Being checked')).toBeVisible()
  await expect(page.getByText('Problem reported')).toBeVisible()
  await expectGood(page)

  await others.decide(id, 'complaint', 'request_changes', 'Which room is it in?')
  await page.goto('/customer')
  const waiting = page.getByRole('region', { name: 'Needs your attention' })
  await expect(waiting.getByText('Which room is it in?')).toBeVisible()
  await expectGood(page)
  await waiting.getByRole('link', { name: `We have a question · ${reference}` }).click()
  await page.getByRole('button', { name: 'Answer', exact: true }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await expectGood(page)
  await page.getByRole('textbox', { name: 'Your answer' }).fill('In the kitchen.')
  await page.getByRole('button', { name: 'Send answer' }).click()
  await expect(page.getByText('Thank you. Our team has your answer.')).toBeVisible()
  await expect(page.getByText('Question answered')).toBeVisible()

  await others.startWork(id)
  await others.finishWork(id)
  await page.goto('/customer')
  await waiting.getByRole('link', { name: `Is it fixed? · ${reference}` }).click()
  const question = page.getByRole('region', { name: 'Is it fixed?' })
  await expect(question.getByText(/If we don’t hear from you, we will close this on/)).toBeVisible()
  const done = page.getByRole('region', { name: 'What we did' })
  await expect(done).toContainText('Cleaned the drain line.')
  // Nobody chose to show this one.
  await expect(page.getByText('The water runs off again.')).toHaveCount(0)
  await expectGood(page)

  await done.getByRole('link', { name: 'Open to print or save' }).click()
  await expect(title(page, `What we did · ${reference}`)).toBeVisible()
  await expect(page.getByText('Not on the list')).toBeVisible()
  await expectGood(page)
  // On paper, only the report.
  await page.emulateMedia({ media: 'print' })
  await expect(page.getByRole('main')).toContainText('Cleaned the drain line.')
  await expect(page.getByRole('navigation')).toHaveCount(0)
  await expect(page.getByRole('button')).toHaveCount(0)
  await page.emulateMedia({ media: null })
  await page.getByRole('link', { name: reference, exact: true }).click()
  await question.getByRole('button', { name: 'Yes, it’s fixed' }).click()

  await expect(page.getByText('You told us that the problem is fixed.')).toBeVisible()
  await expect(page.getByText('Confirmed as fixed')).toBeVisible()
  // The customer learns that staff did it, and never who.
  await expect(page.getByText(/Demo Admin|Amir Raza/)).toHaveCount(0)
  expect((await others.complaint(id)).status).toBe('completed')

  await page.getByRole('link', { name: 'Complaints', exact: true }).click()
  await page.getByRole('button', { name: 'Finished' }).click()
  await page.getByRole('searchbox').fill(reference)
  await expect(page.getByRole('link', { name: reference, exact: true })).toBeVisible()
  await expect(page).toHaveURL(new RegExp(`state=finished&q=${reference}`))
  await expectGood(page)
})

test('finds that the problem is known, and adds to it or reports it anyway', async ({
  page,
  request,
}) => {
  const others = new Others(request)
  const known = await others.report('Water under the air conditioner.')
  await signInAs(page, 'Farah Malik')
  await page.getByRole('link', { name: 'Report a problem' }).click()
  await page.getByRole('searchbox').fill('DEMO-AC-1')
  await expect(page.getByRole('radio', { name: /^Water pump/ })).toBeHidden()
  await page.getByRole('radio', { name: /^Air conditioning unit/ }).check()
  await page.getByRole('textbox', { name: 'What is wrong?' }).fill('It drips on the floor.')
  const panel = page.getByRole('region', { name: 'Is it one of these?' })
  const add = panel.getByRole('button', { name: `Add details to ${known.display_reference}` })
  await expect(add).toBeVisible()
  await expectGood(page)

  // Sent in spite of the hint: the backend refuses, and nothing is lost.
  await page.getByRole('button', { name: 'Send report' }).click()
  await expect(panel.getByText(/Nothing was sent yet/)).toBeVisible()
  await expect(panel).toBeFocused()
  await expectGood(page)

  await add.click()
  const note = page.getByRole('dialog')
  await expect(note.getByRole('textbox')).toHaveValue('It drips on the floor.')
  await note.getByRole('button', { name: 'Add details' }).click()
  await expect(title(page, known.display_reference)).toBeVisible()
  await expect(
    page.getByRole('region', { name: 'Added details' }).getByText('It drips on the floor.'),
  ).toBeVisible()
  await expectGood(page)

  await page.goto('/customer/complaints/new')
  await page.getByRole('radio', { name: /^Air conditioning unit/ }).check()
  await page.getByRole('textbox', { name: 'What is wrong?' }).fill('The remote is broken.')
  await expect(panel).toBeVisible()
  await page.getByRole('button', { name: 'Send report' }).click()
  await page.getByRole('button', { name: 'No, report it anyway' }).click()
  await expect(title(page, /^FO-/)).toBeVisible()
  const second = complaintId(page)
  expect(second).not.toBe(known.complaint_id)

  // Before any work, it is cancelled at once.
  await page.getByRole('button', { name: 'Cancel complaint' }).click()
  await page.getByRole('textbox', { name: 'Why?' }).fill('The battery was empty.')
  await expectGood(page)
  await page.getByRole('dialog').getByRole('button', { name: 'Cancel complaint' }).click()
  await expect(page.getByText(/^FO-\d+ is cancelled\.$/)).toBeVisible()
  await expect(page.getByText('Reason: The battery was empty.')).toBeVisible()
  expect((await others.complaint(second)).status).toBe('cancelled')
  await others.decide(known.complaint_id, 'complaint', 'reject', 'This was only a test.')
})

test('asks to cancel once the work has started', async ({ page, request }) => {
  const others = new Others(request)
  const { complaint_id: id } = await others.report('It is too cold.')
  await others.decide(id, 'complaint', 'approve')
  await others.assign(id)
  await openComplaint(page, id)
  const cancel = page.getByRole('button', { name: 'Cancel complaint' })
  await expect(cancel).toBeVisible()

  // The technician starts while the customer is writing.
  await cancel.click()
  await page.getByRole('textbox', { name: 'Why?' }).fill('We bought a new one.')
  await others.start(id)
  await page
    .getByRole('dialog')
    .getByRole('button', { name: /cancel/i })
    .click()

  await expect(page.getByText('We have asked our team to cancel it.')).toBeVisible()
  const request_ = page.getByRole('region', { name: 'Your request to cancel' })
  await expect(request_).toContainText('Our team decides')
  await expect(page.getByRole('button', { name: /cancel/i })).toHaveCount(0)
  await expectGood(page)
  expect((await others.complaint(id)).status).toBe('in_progress')

  await others.decide(id, 'cancellation_request', 'approve')
  await page.reload()
  await expect(page.getByText('Nobody works on this any more.')).toBeVisible()
})

test('says that it is not fixed, and reports it again after the team disagrees', async ({
  page,
  request,
}) => {
  const others = new Others(request)
  const { complaint_id: id, display_reference: reference } = await others.report('It leaks.')
  await others.startWork(id)
  await others.finishWork(id)
  await openComplaint(page, id)
  await page.getByRole('button', { name: 'No, still a problem' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('button', { name: 'Send' }).click()
  await expect(dialog.getByText('Tell us what is still wrong.')).toBeVisible()
  await expectGood(page)
  await dialog.getByRole('textbox').fill('There is still water.')
  await dialog.getByRole('button', { name: 'Send' }).click()
  await expect(page.getByText('Thank you. Our team looks at it again.')).toBeVisible()
  await expect(page.getByText('Reported as not fixed')).toBeVisible()

  await others.decide(id, 'complaint', 'reject', 'That is rain from the window.')
  await page.reload()
  await expect(page.getByText('That is rain from the window.')).toBeVisible()
  await page.getByRole('link', { name: 'Report it again' }).click()

  await expect(page.getByText(/This goes on with/)).toContainText(reference)
  await expect(page.getByRole('radio', { name: /^Air conditioning unit/ })).toBeChecked()
  await expectGood(page)
  await page.getByRole('textbox', { name: 'What is wrong?' }).fill('It was not the rain.')
  await page.getByRole('button', { name: 'Send report' }).click()
  // Other tests may have open complaints about the same equipment.
  const anyway = page.getByRole('button', { name: 'No, report it anyway' })
  const together = page.getByRole('region', { name: 'Belongs together' })
  await expect(anyway.or(together)).toBeVisible()
  if (await anyway.isVisible()) await anyway.click()

  await expect(together.getByRole('link', { name: reference })).toBeVisible()
  await others.decide(complaintId(page), 'complaint', 'reject', 'This was only a test.')
})

/** No complaint here is two years old. So the page gets the answer that the backend gives then. */
for (const [who, address] of [
  ['Farah Malik', '/customer/complaints'],
  ['Demo Admin', '/admin/complaints'],
] as const) {
  test(`${who} reads that the details of an old complaint were deleted`, async ({
    page,
    request,
  }) => {
    const others = new Others(request)
    const { complaint_id: id } = await others.report('The words of this one are gone.')
    const old = {
      description: '',
      symptoms: {},
      notes: [],
      content_deleted_at: '2029-01-03T09:00:00Z',
    }
    await page.route(`**/api/v1/complaints/${id}`, async (route) => {
      const response = await route.fetch()
      await route.fulfill({ response, json: { ...(await response.json()), ...old } })
    })
    await signInAs(page, who)
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
    await page.goto(`${address}/${id}`)

    await expect(page.getByText(/^What was written here, and the photos/)).toContainText(
      '3 Jan 2029',
    )
    await expect(page.getByText('The words of this one are gone.')).toHaveCount(0)
    await expectGood(page)
    await others.cancel(id)
  })
}
