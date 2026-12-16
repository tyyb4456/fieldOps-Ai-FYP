import { expect, test, type Page } from '@playwright/test'
import { Others } from './others'
import { expectAccessible, expectNoSidewaysScroll, signInAs } from './people'

/** Cards in the chat, on a phone and on a desktop. What others do comes to the open chat. */

async function expectGood(page: Page) {
  await expectAccessible(page)
  await expectNoSidewaysScroll(page)
}

const messages = (page: Page) => page.getByRole('region', { name: 'Messages' })
const card = (page: Page, name: string) => messages(page).getByRole('group', { name, exact: true })
const heading = (page: Page, name: string) => page.getByRole('heading', { name })
/** The open chat looks every ten seconds. */
const LOOK = { timeout: 20_000 }

test('a customer answers in the chat and sees what happens', async ({ page, request }) => {
  const others = new Others(request)
  const { complaint_id: id } = await others.report('It is loud at night.')
  await others.decide(id, 'complaint', 'request_changes', 'In which room is it loud?')
  await signInAs(page, 'Farah Malik')
  await expect(heading(page, 'Home')).toBeVisible()
  await page.goto(`/customer/complaints/${id}`)
  await page.getByRole('button', { name: 'Chat about this complaint' }).click()

  // It was asked before there was a chat.
  const question = card(page, 'We have a question')
  await expect(question).toContainText('In which room is it loud?')
  await expectGood(page)
  await question.getByRole('button', { name: 'Answer' }).click()
  const dialog = page.getByRole('dialog')
  await expectGood(page)
  await dialog.getByRole('textbox').first().fill('Room 204.')
  await dialog.getByRole('button', { name: 'Send answer' }).click()
  await expect(dialog).toBeHidden()
  await expect(question).toContainText('Room 204.')
  await expect(question.getByRole('button')).toHaveCount(0)
  await expectGood(page)

  // Nothing is loaded again by the person from here on.
  await others.startWork(id)
  await expect(card(page, 'We accepted your complaint.')).toBeVisible(LOOK)
  await expect(card(page, 'The technician has started.')).toContainText('In progress', LOOK)
  await others.finishWork(id)
  const fixed = card(page, 'Is it fixed?')
  await expect(fixed).toBeVisible(LOOK)
  await expect(page.getByRole('status', { name: 'New cards in this chat' })).toContainText(
    'Is it fixed?',
  )
  await expectGood(page)
  await fixed.getByRole('button', { name: 'Yes, it’s fixed' }).click()
  await expect(card(page, 'The complaint is completed.')).toContainText('You can reopen it until')
  await expect(fixed.getByRole('button')).toHaveCount(0)
  await expectGood(page)

  // Everything is at the server, and only once.
  await page.reload()
  await expect(messages(page).getByRole('group')).toHaveCount(6)
  await expect(question).toContainText('Room 204.')
})

test('an admin goes from the chat to what waits for a decision', async ({ page, request }) => {
  const others = new Others(request)
  const { complaint_id: id } = await others.report('It smells burnt.')
  await signInAs(page, 'Demo Admin')
  await expect(heading(page, 'Overview')).toBeVisible()
  await page.goto(`/admin/complaints/${id}`)
  await page.getByRole('button', { name: 'Chat about this complaint' }).click()

  const waiting = page.getByRole('region', { name: 'Waits for your decision' })
  await expect(waiting.getByRole('link', { name: /Check the complaint/ })).toBeVisible()
  await expect(waiting.getByRole('button')).toHaveCount(0)
  await expectGood(page)
  // Another admin decides. Then it is somebody else's turn, and something new waits.
  await others.decide(id, 'complaint', 'approve')
  const next = waiting.getByRole('link', { name: /Choose a technician/ })
  await expect(next).toBeVisible(LOOK)
  await expect(waiting.getByRole('link')).toHaveCount(1)
  await next.click()
  await expect(page).toHaveURL(/\/admin\/reviews\//)
  await expect(page.getByRole('main').getByRole('heading').first()).toBeVisible()

  await others.cancel(id)
  await page.goBack()
  await expect(messages(page)).toBeVisible()
  await expect(waiting).toBeHidden(LOOK)
})

test('a technician adds what is missing in the report', async ({ page, request }) => {
  const others = new Others(request)
  const { complaint_id: id } = await others.report('It stops after a minute.')
  await others.startWork(id)
  const { work_orders } = await others.complaint(id)
  await signInAs(page, 'Amir Raza')
  await expect(heading(page, 'My jobs')).toBeVisible()
  await page.goto(`/technician/jobs/${work_orders.at(-1)!.work_order_id}`)
  await page.getByRole('button', { name: 'Ask about this job' }).click()
  await expect(page.getByText('There are no messages yet.')).toBeVisible()

  await others.sendReport(id, null)
  const missing = card(page, 'Something is missing in your report')
  await expect(missing).toBeVisible(LOOK)
  await expectGood(page)
  await missing.getByRole('button', { name: 'Add what is missing' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('radio', { name: 'Fixed', exact: true }).check()
  await dialog.getByRole('button', { name: 'Send answer' }).click()
  await expect(dialog).toBeHidden()
  await expect(missing).toContainText('Answered by Amir Raza')
  await expect(missing.getByRole('button')).toHaveCount(0)

  await others.decide(id, 'report', 'request_changes', 'Which filter did you use?')
  const back = card(page, 'Your report came back')
  await expect(back).toContainText('Which filter did you use?', LOOK)
  await expectGood(page)
  await back.getByRole('link', { name: 'Go to the report' }).click()
  await expect(page.getByRole('button', { name: 'Change the report' })).toBeVisible()

  await others.cancel(id)
})
