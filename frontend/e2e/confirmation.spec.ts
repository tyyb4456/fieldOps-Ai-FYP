import { expect, test, type Page } from '@playwright/test'
import { Others } from './others'
import { expectAccessible, expectNoSidewaysScroll, signInAs } from './people'

/**
 * What the assistant prepares and the customer confirms. No model takes part: a message such as
 * "/cancel_complaint We bought a new one." uses this tool (backend/devtools/rehearsal.py).
 */

async function expectGood(page: Page) {
  await expectAccessible(page)
  await expectNoSidewaysScroll(page)
}

const messages = (page: Page) => page.getByRole('region', { name: 'Messages' })
const cards = (page: Page, name: RegExp) => messages(page).getByRole('group', { name })
/** The open chat looks every ten seconds. */
const LOOK = { timeout: 20_000 }

async function openChat(page: Page, id: string) {
  await signInAs(page, 'Farah Malik')
  await expect(page.getByRole('heading', { name: 'Home' })).toBeVisible()
  await page.goto(`/customer/complaints/${id}`)
  await page.getByRole('button', { name: 'Chat about this complaint' }).click()
  await expect(messages(page)).toBeVisible()
}

async function use(page: Page, tool: string, text: string) {
  await page.getByRole('textbox', { name: 'Your message' }).fill(`/${tool} ${text}`)
  await page.getByRole('button', { name: 'Send', exact: true }).click()
}

test('a customer says no, and then cancels the complaint on the card', async ({
  page,
  request,
}) => {
  const others = new Others(request)
  const { complaint_id: id, display_reference: reference } = await others.report('It hums.')
  await openChat(page, id)
  const name = new RegExp(`Cancel complaint ${reference}`)

  await use(page, 'cancel_complaint', 'Humne naya AC khareed liya hai.')
  const first = cards(page, name).first()
  await expect(first).toContainText('This will be saved:')
  await expect(first).toContainText('Humne naya AC khareed liya hai.')
  await expect(messages(page).getByText('Prepared a card to cancel the complaint')).toBeVisible()
  await expectGood(page)
  await first.getByRole('button', { name: 'No, keep it' }).click()
  await expect(first).toContainText('The complaint was not cancelled.')
  await expect(first.getByRole('button')).toHaveCount(0)
  expect((await others.complaint(id)).status).toBe('pending_admin_review')
  await expectGood(page)

  // Another card, and now with the keyboard only.
  await use(page, 'cancel_complaint', 'Ab zaroorat nahi.')
  const second = cards(page, name).last()
  await expect(second.getByRole('button', { name: 'Yes, cancel it' })).toBeVisible()
  await second.getByRole('button', { name: 'Yes, cancel it' }).focus()
  await page.keyboard.press('Enter')
  await expect(second).toContainText('You confirmed this. The complaint is cancelled.')
  await expect(cards(page, /^The complaint is cancelled\.$/)).toBeVisible(LOOK)
  expect((await others.complaint(id)).status).toBe('cancelled')
  await expectGood(page)

  // Everything is at the server.
  await page.reload()
  await expect(second).toContainText('You confirmed this.')
  await second.getByRole('link', { name: 'Open the complaint' }).click()
  await expect(page.getByText('Ab zaroorat nahi.').first()).toBeVisible()
})

test('the button says what it does now, also when work has started meanwhile', async ({
  page,
  request,
}) => {
  const others = new Others(request)
  const { complaint_id: id } = await others.report('It smells.')
  await openChat(page, id)
  await use(page, 'cancel_complaint', 'We do not need it any more.')
  const card = cards(page, /Cancel complaint/)
  await expect(card.getByRole('button', { name: 'Yes, cancel it' })).toBeVisible()

  await others.startWork(id)
  await expect(card.getByRole('button', { name: 'Ask to cancel' })).toBeVisible(LOOK)
  await expect(card).toContainText('our team decides')
  await expectGood(page)
  await card.getByRole('button', { name: 'Ask to cancel' }).click()
  await expect(card).toContainText('We asked our team to cancel it, and they decide.')
  await expect(cards(page, /^Request to cancel$/)).toBeVisible(LOOK)
  expect((await others.complaint(id)).status).toBe('in_progress')
  await others.cancel(id)
})

test('an answer and a note from the chat', async ({ page, request }) => {
  const others = new Others(request)
  const { complaint_id: id } = await others.report('It is loud at night.')
  await others.decide(id, 'complaint', 'request_changes', 'In which room is it loud?')
  await openChat(page, id)

  await use(page, 'submit_requested_information', 'Kamra 204 mein.')
  const card = cards(page, /Send your answer/)
  await expect(card).toContainText('Our question: In which room is it loud?')
  await expectGood(page)
  await card.getByRole('button', { name: 'Send answer' }).click()
  await expect(card).toContainText('Our team has your answer.')
  // The question itself is answered too, and has no button any more.
  const question = cards(page, /^We have a question$/)
  await expect(question).toContainText('Kamra 204 mein.')
  await expect(question.getByRole('button')).toHaveCount(0)

  await use(page, 'add_complaint_note', 'Raat ko awaz zyada hoti hai.')
  await expect(messages(page).getByText('Saved your details')).toBeVisible()
  await page.goto(`/customer/complaints/${id}`)
  await expect(page.getByText('Raat ko awaz zyada hoti hai.', { exact: true })).toHaveCount(1)
  await others.cancel(id)
})
