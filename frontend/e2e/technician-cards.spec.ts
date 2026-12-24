import { expect, test, type Page } from '@playwright/test'
import { Others } from './others'
import { expectAccessible, expectNoSidewaysScroll, signInAs } from './people'

/**
 * What the assistant prepares and the technician sends (Phase 9, Part C). No model takes part: a
 * message such as "/report_blocker No key." uses this tool (backend/devtools/rehearsal.py).
 */

async function expectGood(page: Page) {
  // A message that fades out has less contrast than it really has.
  await expect(page.locator('[data-sonner-toast]')).toHaveCount(0, { timeout: 15_000 })
  await expectAccessible(page)
  await expectNoSidewaysScroll(page)
}

const messages = (page: Page) => page.getByRole('region', { name: 'Messages' })
/** Each step waits for a whole answer in the background. */
const LOOK = { timeout: 20_000 }
const card = (page: Page, name: RegExp) => messages(page).getByRole('group', { name })

async function ask(page: Page, text: string) {
  await page.getByRole('textbox', { name: 'Your message' }).fill(text)
  await page.getByRole('button', { name: 'Send', exact: true }).click()
}

const use = (page: Page, tool: string, words: object = {}) =>
  ask(page, `/${tool} ${JSON.stringify(words)}`)

/** Drawn in the browser, so it is a real photo. */
const choosePhoto = (page: Page, name: string) =>
  page.getByTestId('choose-files').evaluate(async (input: HTMLInputElement, called) => {
    const canvas = document.createElement('canvas')
    canvas.width = 320
    canvas.height = 200
    canvas.getContext('2d')!.fillRect(0, 0, 320, 200)
    const blob = await new Promise<Blob>((done) =>
      canvas.toBlob((made) => done(made!), 'image/png'),
    )
    const chosen = new DataTransfer()
    chosen.items.add(new File([blob], called, { type: 'image/png' }))
    input.files = chosen.files
    input.dispatchEvent(new Event('change', { bubbles: true }))
  }, name)

test('a technician sends a blocker, a photo, the report and an answer from the chat', async ({
  page,
  request,
}, info) => {
  // One long way with many answers.
  test.slow()
  const others = new Others(request)
  const { complaint_id: id } = await others.report('The belt of the fan squeaks.')
  await others.startWork(id)
  const { work_orders } = await others.complaint(id)
  const { work_order_id, display_reference: reference } = work_orders.at(-1)!
  await signInAs(page, 'Amir Raza')
  await expect(page.getByRole('heading', { name: 'My jobs' })).toBeVisible()
  await page.goto(`/technician/jobs/${work_order_id}`)
  await page.getByRole('button', { name: 'Ask about this job' }).click()
  await expect(messages(page)).toBeVisible()

  await use(page, 'report_blocker', { reason: 'no_access', text: 'Chabi nahi hai' })
  const blocker = card(page, new RegExp(`cannot go on with ${reference}`))
  await expect(blocker).toContainText('No access to the place or the equipment', LOOK)
  await expect(blocker).toContainText('Chabi nahi hai')
  await expectGood(page)
  await ask(page, 'Haan, bhej do.')
  await expect(messages(page).getByText(/I am only a stand-in/)).toBeVisible(LOOK)
  await blocker.getByRole('button', { name: 'Tell our team' }).click()
  await expect(blocker).toContainText('Our team sees now that you cannot go on.')
  await expect(blocker.getByRole('button')).toHaveCount(0)

  await use(page, 'attach_evidence')
  const files = card(page, new RegExp(`Add photos and files to ${reference}`))
  await files.getByRole('button', { name: 'Add photos and files' }).click()
  const dialog = page.getByRole('dialog')
  await choosePhoto(page, 'belt.png')
  await expect(dialog.getByText('1 of 1 sent.')).toBeVisible(LOOK)
  await expectGood(page)
  await dialog.getByRole('button', { name: 'Done' }).click()
  await expect(files).toContainText('You added photos or files to the job.', LOOK)
  await expect(files).toContainText('belt.png')

  await use(page, 'submit_completion_details', { work_done: 'Belt badal di' })
  await expect(messages(page).getByText(/whether the problem is fixed/)).toBeVisible(LOOK)
  await use(page, 'submit_completion_details', {
    fixed: true,
    fixed_words: 'Ab theek chal raha hai',
    work_done: 'Belt badal di',
    seen: 'Awaz nahi aati',
  })
  const report = card(page, new RegExp(`Send the report for ${reference}`))
  await expect(report).toContainText('Belt badal di', LOOK)
  await expect(report).toContainText('You wrote:')
  await expectGood(page)
  await page.screenshot({ path: info.outputPath('report-card.png'), fullPage: true })
  expect((await others.complaint(id)).status).toBe('in_progress')
  await report.getByRole('button', { name: 'Send report' }).click()
  await expect(report).toContainText('Your report was sent, and our team checks it.')

  await others.decide(id, 'report', 'request_changes', 'Which belt did you use?')
  await others.waitForQuestion(id)
  await use(page, 'submit_requested_information', { parts: 'Belt 8 mm' })
  const answer = card(page, new RegExp(`Send your answer about ${reference}`))
  await expect(answer).toContainText('Our question: Which belt did you use?', LOOK)
  await expectGood(page)
  await answer.getByRole('button', { name: 'Send answer' }).click()
  await expect(answer).toContainText('Our team has your answer')

  await answer.getByRole('link', { name: 'Open the job' }).click()
  await expect(page.getByRole('heading', { name: 'Report, version 2' })).toBeVisible()
  await expect(page.getByRole('main')).toContainText('Belt 8 mm')
  // An open job would count for the other tests.
  await others.decide(id, 'report', 'request_changes', 'This was only a test.')
  await others.cancel(id)
})
