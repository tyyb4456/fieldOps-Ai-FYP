import { expect, test, type Page } from '@playwright/test'
import { Others } from './others'
import { expectAccessible, expectNoSidewaysScroll, signInAs } from './people'

/** Every screen of the technician, as one person on a phone and on a desktop. */

async function expectGood(page: Page) {
  await expectAccessible(page)
  await expectNoSidewaysScroll(page)
}

const title = (page: Page, name: string | RegExp) => page.getByRole('heading', { level: 1, name })
const box = (page: Page, name: string | RegExp) =>
  page.getByRole('dialog').getByRole('textbox', { name })
const inDialog = (page: Page, name: string) =>
  page.getByRole('dialog').getByRole('button', { name, exact: true })

async function signIn(page: Page) {
  await signInAs(page, 'Amir Raza')
  await expect(title(page, 'My jobs')).toBeVisible()
}

test('does a job and reports it', async ({ page, request }) => {
  const others = new Others(request)
  const { complaint_id: id } = await others.report('Water runs out of the air conditioner.', {
    severity: 'safety_risk',
  })
  await others.decide(id, 'complaint', 'approve')
  await others.assign(id)
  const reference = (await others.complaint(id)).work_orders[0]!.display_reference

  await signIn(page)
  const job = page.getByRole('link', { name: `${reference} · Air conditioning unit` })
  await expect(job).toBeVisible()
  await expectGood(page)
  await job.click()
  await expect(title(page, `Job ${reference}`)).toBeVisible()
  await expectGood(page)
  await page.getByRole('button', { name: 'Start the work' }).click()
  await expect(page.getByText('The work has started.')).toBeVisible()

  await page.getByRole('button', { name: 'Add an update' }).click()
  await page.getByRole('radio', { name: 'A measurement' }).check()
  await box(page, 'What did you measure?').fill('Pressure')
  await inDialog(page, 'Save update').click()
  await expect(page.getByText('Write the unit, for example bar.')).toBeVisible()
  await expectGood(page)
  await box(page, 'Value').fill('2,50')
  await box(page, 'Unit').fill('bar')
  await inDialog(page, 'Save update').click()
  await expect(page.getByRole('region', { name: 'During the work' })).toContainText(
    'Measured: Pressure 2.50 bar',
  )
  await expectGood(page)

  await page.getByRole('button', { name: 'I cannot go on' }).click()
  await inDialog(page, 'Tell our team').click()
  await expect(page.getByText('Write what is in the way.')).toBeVisible()
  await expectGood(page)
  await page.getByRole('radio', { name: 'A part is missing' }).check()
  await box(page, 'Describe it').fill('The new seal is in the van.')
  await inDialog(page, 'Tell our team').click()
  const blocked = page.getByRole('region', { name: 'You cannot go on' })
  await expect(blocked).toContainText('A part is missing: The new seal is in the van.')
  await expectGood(page)
  await blocked.getByRole('button', { name: 'I can go on' }).click()
  await expect(page.getByRole('region', { name: 'Could not go on before' })).toBeVisible()
  await expectGood(page)

  await page.getByRole('button', { name: 'Add a part' }).click()
  await box(page, 'Which part did you use?').fill('Seal 12 mm')
  await expectGood(page)
  await inDialog(page, 'Save part').click()
  await expect(page.getByRole('region', { name: 'During the work' })).toContainText(
    'Part used: Seal 12 mm',
  )

  await page.getByRole('button', { name: 'Finish and report' }).click()
  // What was written down is there already.
  await expect(box(page, 'What did you see?')).toHaveValue('Pressure: 2.50 bar')
  await expect(box(page, /Which parts did you use/)).toHaveValue('Seal 12 mm')
  await inDialog(page, 'Send report').click()
  await expect(page.getByText('Choose an answer.')).toBeVisible()
  await expectGood(page)
  await page.getByRole('radio', { name: 'Yes, it is fixed' }).check()
  await box(page, 'What did you do?').fill('Cleaned the drain line.\nChanged the seal.')
  await box(page, 'What did you see?').fill('The water runs off again.')
  await inDialog(page, 'Send report').click()
  await expect(page.getByText('Your report was sent. Our team checks it.')).toBeVisible()
  await expect(page.getByText(/If something is missing, it comes back here/)).toBeVisible()
  await expectGood(page)

  await others.decide(id, 'report', 'approve')
  await others.waitFor(id, 'awaiting_customer_confirmation')
  await page.goto('/technician')
  await page.getByRole('button', { name: 'Finished' }).click()
  await expect(job).toBeVisible()
  await expectGood(page)
  await others.confirm(id)
})

test('changes a report that came back', async ({ page, request }) => {
  const others = new Others(request)
  const { complaint_id: id, display_reference: complaint } = await others.report('It is loud.')
  await others.startWork(id)
  await others.sendReport(id)
  await others.decide(id, 'report', 'request_changes', 'Which parts did you use?')

  await signIn(page)
  const waiting = page.getByRole('region', { name: 'Needs your attention' })
  await expect(waiting.getByText('Which parts did you use?')).toBeVisible()
  await expectGood(page)
  await waiting.getByRole('link', { name: `Your report came back · ${complaint}` }).click()
  await expect(page.getByRole('region', { name: 'Your report came back' })).toBeVisible()
  await expectGood(page)
  await page.getByRole('button', { name: 'Change the report' }).click()
  await expect(box(page, 'What did you do?')).toHaveValue('Cleaned the drain line.')
  await box(page, /Which parts did you use/).fill('Seal 12 mm')
  await expectGood(page)
  await inDialog(page, 'Send report').click()
  await expect(page.getByRole('heading', { name: 'Report, version 2' })).toBeVisible()
  await expectGood(page)

  await others.decide(id, 'report', 'request_changes', 'This was only a test.')
  await others.cancel(id)
})

test('adds what is missing in a report', async ({ page, request }) => {
  const others = new Others(request)
  const { complaint_id: id, display_reference: complaint } = await others.report('The fan rattles.')
  await others.startWork(id)
  await others.sendReport(id, null)
  await others.waitForQuestion(id)

  await signIn(page)
  await page
    .getByRole('link', { name: `Something is missing in your report · ${complaint}` })
    .click()
  await expect(title(page, /^Job WO-/)).toBeVisible()
  await expectGood(page)
  await page.getByRole('button', { name: 'Add what is missing' }).click()
  await inDialog(page, 'Send answer').click()
  await expect(page.getByText('This is required.')).toBeVisible()
  await page.getByRole('radio', { name: 'Not fixed' }).check()
  await inDialog(page, 'Send answer').click()
  // Whether a reason is needed depends on the answer, and the backend knows it.
  await expect(box(page, /Why is it not fixed/)).toBeFocused()
  await expectGood(page)
  await box(page, /Why is it not fixed/).fill('The motor is broken.')
  await inDialog(page, 'Send answer').click()
  await expect(page.getByText('Your report was sent. Our team checks it.')).toBeVisible()
  await expect(page.getByText('The motor is broken.')).toBeVisible()

  expect((await others.complaint(id)).status).toBe('pending_report_review')
  await others.decide(id, 'report', 'request_changes', 'This was only a test.')
  await others.cancel(id)
})

test('loses the job while writing the report, but not the text', async ({ page, request }) => {
  const others = new Others(request)
  const { complaint_id: id } = await others.report('It is too cold.')
  await others.startWork(id)
  const { display_reference: reference } = (await others.complaint(id)).work_orders[0]!
  await signIn(page)
  await page.getByRole('link', { name: new RegExp(`^${reference} `) }).click()
  await page.getByRole('button', { name: 'Finish and report' }).click()
  await page.getByRole('radio', { name: 'Yes, it is fixed' }).check()
  await box(page, 'What did you do?').fill('Changed the thermostat.')
  await box(page, 'What did you see?').fill('22 degrees.')
  await others.cancel(id)
  await inDialog(page, 'Send report').click()

  await expect(page.getByRole('dialog').getByRole('alert')).toBeVisible()
  await expect(page.getByText(/This is not possible any more/)).toBeVisible()
  await expect(box(page, 'What did you do?')).toHaveValue('Changed the thermostat.')
  await expect(inDialog(page, 'Send report')).toBeDisabled()
  await expectGood(page)
  await inDialog(page, 'Close').click()
  await expect(page.getByText('This is not one of your jobs')).toBeVisible()
  await expectGood(page)
  await page.getByRole('link', { name: 'Go to my jobs' }).click()
  await expect(title(page, 'My jobs')).toBeVisible()
})

test('starts the next job with a finger, and not by a touch', async ({ page, request }, info) => {
  test.skip(info.project.name !== 'phone', 'Only a phone has a finger.')
  const others = new Others(request)
  const { complaint_id: id } = await others.report('The air conditioner blows warm air.')
  await others.decide(id, 'complaint', 'approve')
  await others.assign(id)
  await signIn(page)
  const slide = page.getByRole('button', { name: 'Start the work' })
  // Not below the navigation.
  await slide.evaluate((button) => button.scrollIntoView({ block: 'center' }))
  const { x, y, width, height } = (await slide.boundingBox())!
  const middle = y + height / 2

  await page.touchscreen.tap(x + width / 2, middle)
  await expect(page.getByRole('button', { name: 'Tap again to do it' })).toBeVisible()
  await expectGood(page)
  // The question goes away by itself.
  await expect(slide).toBeVisible({ timeout: 10_000 })

  const browser = await page.context().newCDPSession(page)
  const touch = (type: 'touchStart' | 'touchMove' | 'touchEnd', to?: number) =>
    browser.send('Input.dispatchTouchEvent', {
      type,
      touchPoints: to === undefined ? [] : [{ x: x + to, y: middle }],
    })
  await touch('touchStart', 30)
  for (let to = 45; to < width; to += 15) await touch('touchMove', to)
  await touch('touchEnd')

  await expect(page.getByText('The work has started.')).toBeVisible()
  await expect(slide).toBeHidden()
  await others.cancel(id)
})
