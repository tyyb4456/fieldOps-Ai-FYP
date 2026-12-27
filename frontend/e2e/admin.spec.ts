import { expect, test, type Page } from '@playwright/test'
import { Others } from './others'
import { expectAccessible, expectNoSidewaysScroll, signInAs } from './people'

/** Every screen of the admin, as one person on a phone and on a desktop. */

async function expectGood(page: Page) {
  await expectAccessible(page)
  await expectNoSidewaysScroll(page)
}

const title = (page: Page, name: string | RegExp) => page.getByRole('heading', { level: 1, name })
const inDialog = (page: Page, name: string) =>
  page.getByRole('dialog').getByRole('button', { name, exact: true })

async function signIn(page: Page) {
  await signInAs(page, 'Demo Admin')
  await expect(title(page, 'Overview')).toBeVisible()
}

async function openComplaint(page: Page, id: string) {
  await page.goto(`/admin/complaints/${id}`)
  await expect(title(page, /^FO-/)).toBeVisible()
}

test('approves a complaint, chooses a technician, and checks the report', async ({
  page,
  request,
}) => {
  const others = new Others(request)
  const { complaint_id: id, display_reference: reference } = await others.report(
    'Water runs out of the air conditioner.',
    { severity: 'safety_risk' },
  )
  await signIn(page)
  const waiting = page.getByRole('region', { name: 'Needs your attention' })
  await expect(waiting.getByRole('link', { name: /Complaints to check/ })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Decide next' }).getByRole('link')).not.toHaveCount(
    1,
  )
  await expectGood(page)
  await waiting.getByRole('link', { name: /Complaints to check/ }).click()
  await expect(title(page, 'Reviews')).toBeVisible()
  const link = page.getByRole('link', { name: `${reference} · Check the complaint` })
  await expect(link).toBeVisible()
  await expectGood(page)
  await link.click()

  await expect(title(page, `Check the complaint · ${reference}`)).toBeVisible()
  await expectGood(page)
  await page.getByRole('button', { name: 'Approve' }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await expectGood(page)
  await inDialog(page, 'Approve').click()
  await expect(page.getByText('Approved. The next step runs in the background.')).toBeVisible()

  // The page finds the next step by itself.
  await page.getByRole('link', { name: 'Choose a technician' }).click()
  await expect(title(page, `Choose a technician · ${reference}`)).toBeVisible()
  const can = page.getByRole('region', { name: 'Who can do it, best fit first' })
  await expect(can.getByText('Amir Raza', { exact: true })).toBeVisible()
  // Ranked without a model, and the investigation says only what the database knows.
  await expect(can.getByRole('heading', { name: '1. Amir Raza' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Investigation' })).toContainText(
    'Automatic investigation is off.',
  )
  await expect(page.getByRole('region', { name: 'Your decision' })).toContainText('Attempt 1 of 3')
  await expect(page.getByRole('region', { name: 'Who cannot do it' })).toContainText(
    'Emma OlsenHas time off.',
  )
  await expect(page.getByText('HVAC, Electrical (good to have)')).toBeVisible()
  await expectGood(page)
  await can.getByRole('button', { name: 'Choose Amir Raza' }).click()
  await expectGood(page)
  await inDialog(page, 'Choose Amir Raza').click()
  await expect(page.getByText('Amir Raza has the job.')).toBeVisible()
  await others.waitFor(id, 'assigned')

  await others.start(id)
  await others.sendReport(id)
  await openComplaint(page, id)
  await page.getByRole('link', { name: 'Check the report' }).click()
  await expect(page.getByRole('region', { name: 'The report' })).toContainText(
    'Cleaned the drain line.',
  )
  await expectGood(page)

  // Sent back first: without a text, the form says what is missing.
  await page.getByRole('button', { name: 'Send it back' }).click()
  await inDialog(page, 'Send it back').click()
  await expect(page.getByText('Tell the technician what to change.')).toBeVisible()
  await expectGood(page)
  await page.getByRole('textbox', { name: 'What is missing or wrong?' }).fill('Which parts?')
  await inDialog(page, 'Send it back').click()
  await expect(page.getByText('The technician was asked to change the report.')).toBeVisible()

  await others.waitFor(id, 'in_progress')
  await others.sendReport(id)
  await openComplaint(page, id)
  await page.getByRole('link', { name: 'Check the report' }).click()
  // The customer gets the work, and what the admin adds.
  const customer = page.getByRole('region', { name: 'What the customer will see' })
  await expect(customer.getByRole('checkbox', { name: 'Cleaned the drain line.' })).toBeChecked()
  await customer.getByRole('checkbox', { name: 'The water runs off again.' }).check()
  await expectGood(page)
  await page.getByRole('button', { name: 'Accept the report' }).click()
  await expect(page.getByRole('dialog')).toContainText(
    'The customer will read: 1 line of the work, 1 thing that was seen.',
  )
  await inDialog(page, 'Accept the report').click()
  await expect(page.getByText('Waits for the customer')).toBeVisible()
  await others.waitFor(id, 'awaiting_customer_confirmation')

  await page.getByRole('link', { name: `Everything about ${reference}` }).click()
  await expect(title(page, reference)).toBeVisible()
  await expect(page.getByRole('region', { name: /^Work order WO-/ })).toContainText('Amir Raza')
  await expect(
    page.getByRole('region', { name: 'What the customer sees of the work' }),
  ).toContainText('The water runs off again.')
  await expectGood(page)
  await others.confirm(id)
})

test('finds a complaint, changes it, and withdraws a question', async ({ page, request }) => {
  const others = new Others(request)
  const { complaint_id: id, display_reference: reference } = await others.report('The fan rattles.')
  await others.decide(id, 'complaint', 'request_changes', 'Which room is it in?')
  await signIn(page)
  await page.getByRole('link', { name: 'Complaints', exact: true }).click()
  await expect(title(page, 'Complaints')).toBeVisible()
  await page.getByRole('combobox', { name: 'Status' }).selectOption('Customer was asked')
  await page.getByRole('searchbox').fill(reference)
  await expect(page).toHaveURL(new RegExp(`q=${reference}`))
  await expect(page.getByRole('link', { name: /^FO-/ })).toHaveCount(1)
  await expectGood(page)
  await page.getByRole('link', { name: reference, exact: true }).click()

  await expect(title(page, reference)).toBeVisible()
  await page.getByRole('button', { name: 'Change priority or severity' }).click()
  await page.getByRole('combobox', { name: 'Priority' }).selectOption('Urgent')
  await expectGood(page)
  await inDialog(page, 'Save').click()
  await expect(page.getByText(`${reference} was changed.`)).toBeVisible()
  await expect(page.getByRole('region', { name: 'The problem' })).toContainText('Urgent')

  await page.getByRole('button', { name: 'Withdraw question' }).click()
  await page.getByRole('textbox', { name: 'Why?' }).fill('They called us.')
  await expectGood(page)
  await inDialog(page, 'Withdraw question').click()
  await expect(page.getByRole('link', { name: 'Check the complaint' })).toBeVisible()
  await expectGood(page)

  await page.getByRole('button', { name: 'Cancel complaint' }).click()
  await page.getByRole('textbox', { name: 'Why?' }).fill('This was only a test.')
  await expectGood(page)
  await inDialog(page, 'Cancel complaint').click()
  await expect(page.getByText('Reason: This was only a test.')).toBeVisible()
  expect((await others.complaint(id)).status).toBe('cancelled')
})

test('marks a complaint as a duplicate', async ({ page, request }) => {
  const others = new Others(request)
  const original = await others.report('Water under the air conditioner.')
  const twin = await others.report('It drips on the floor.')
  await signIn(page)
  await openComplaint(page, twin.complaint_id)
  await page.getByRole('button', { name: 'Mark as duplicate' }).click()
  await page.getByRole('searchbox').fill(original.display_reference)
  const choice = page.getByRole('radio', { name: new RegExp(`^${original.display_reference} ·`) })
  await expect(page.getByRole('radio')).toHaveCount(1)
  await choice.check()
  await expectGood(page)
  await inDialog(page, 'Mark as duplicate').click()

  await expect(page.getByText(`The work goes on in ${original.display_reference}.`)).toBeVisible()
  await page.getByRole('link', { name: original.display_reference }).first().click()
  await expect(title(page, original.display_reference)).toBeVisible()
  expect((await others.complaint(twin.complaint_id)).status).toBe('cancelled')
  await others.cancel(original.complaint_id)
})

test('nobody can take the job until a technician is released', async ({ page, request }) => {
  const others = new Others(request)
  // Only Bilal Ahmed can repair pumps there, and takes two jobs at most.
  const report = async (description: string) => {
    const made = await others.report(description, { asset: 'DEMO-PUMP-1' })
    await others.decide(made.complaint_id, 'complaint', 'approve')
    await others.waitFor(made.complaint_id, 'pending_assignment_approval')
    return made
  }
  const first = await report('The pump is loud.')
  const second = await report('The pump stops.')
  const third = await report('The pump drips.')
  await others.assign(first.complaint_id, 'Bilal Ahmed')
  await others.assign(second.complaint_id, 'Bilal Ahmed')
  await others.start(first.complaint_id)
  await others.sendReport(first.complaint_id, 'not_fixed')

  await signIn(page)
  await openComplaint(page, third.complaint_id)
  await page.getByRole('link', { name: 'Choose a technician' }).click()
  await expect(page.getByText('Nobody can take this job now')).toBeVisible()
  await expect(page.getByText('Has enough jobs already (2 of 2).')).toBeVisible()
  await expect(page.getByRole('button', { name: /^Choose/ })).toHaveCount(0)
  await expectGood(page)
  const waits = page.url()

  // A report that says "not fixed" cannot be accepted.
  await openComplaint(page, first.complaint_id)
  await page.getByRole('link', { name: 'Check the report' }).click()
  await expect(page.getByText('The technician says that it is not fixed')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Accept the report' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Take the job from Bilal Ahmed' }).click()
  await page.getByRole('textbox', { name: 'Why?' }).fill('Somebody else tries it.')
  await expectGood(page)
  await inDialog(page, 'Take the job away').click()
  await expect(page.getByText(/^Bilal Ahmed no longer has the job/)).toBeVisible()
  await expect(page.getByRole('link', { name: 'Choose a technician' })).toBeVisible()

  await page.goto(waits)
  await expect(page.getByRole('button', { name: 'Choose Bilal Ahmed' })).toBeVisible()
  for (const { complaint_id } of [first, second, third]) await others.cancel(complaint_id)
})

test('answers a request to cancel after the report', async ({ page, request }) => {
  const others = new Others(request)
  const { complaint_id: id } = await others.report('It is too cold.')
  await others.startWork(id)
  await others.askToCancel(id, 'We bought a new one.')
  // A report that says "fixed" would close the request by itself.
  await others.sendReport(id, 'not_fixed')

  await signIn(page)
  await openComplaint(page, id)
  await page.getByRole('link', { name: 'Request to cancel' }).click()
  await expect(page.getByText('We bought a new one.')).toBeVisible()
  await expect(page.getByText('This cannot be decided at the moment.')).toBeVisible()
  await expectGood(page)
  const asked = page.url()
  await page.getByRole('link', { name: 'Check the report' }).click()
  await page.getByRole('button', { name: 'Send it back' }).click()
  await page.getByRole('textbox', { name: 'What is missing or wrong?' }).fill('Which parts?')
  await inDialog(page, 'Send it back').click()
  await expect(page.getByText('The technician was asked to change the report.')).toBeVisible()

  await page.goto(asked)
  await page.getByRole('button', { name: 'Cancel the complaint' }).click()
  await page.getByRole('textbox', { name: /Message to the customer/ }).fill('No problem.')
  await expectGood(page)
  await inDialog(page, 'Cancel the complaint').click()
  await expect(page.getByText('Nobody works on this any more.')).toBeVisible()
  await expectGood(page)
  expect((await others.complaint(id)).status).toBe('cancelled')
})
