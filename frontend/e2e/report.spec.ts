import { expect, test, type Page } from '@playwright/test'
import { Others } from './others'
import { expectAccessible, expectNoSidewaysScroll, signInAs } from './people'

/**
 * A new problem, reported in the chat. No model takes part: "/create_complaint …" uses this tool
 * (backend/devtools/rehearsal.py).
 */

async function expectGood(page: Page) {
  await expectAccessible(page)
  await expectNoSidewaysScroll(page)
}

const messages = (page: Page) => page.getByRole('region', { name: 'Messages' })
const cards = (page: Page) => messages(page).getByRole('group', { name: 'Report this problem?' })
/** The open chat looks every ten seconds. */
const LOOK = { timeout: 20_000 }

async function openNewChat(page: Page) {
  await signInAs(page, 'Farah Malik')
  await expect(page.getByRole('heading', { name: 'Home' })).toBeVisible()
  await page.goto('/customer/conversations')
  await page.getByRole('button', { name: 'Report a problem in the chat' }).click()
  await expect(messages(page).getByText('Tell us what is wrong')).toBeVisible()
}

async function say(page: Page, text: string) {
  await page.getByRole('textbox', { name: 'Your message' }).fill(text)
  await page.getByRole('button', { name: 'Send', exact: true }).click()
}

test('a customer reports a problem in the chat, and the chat is about it', async ({
  page,
  request,
}) => {
  const others = new Others(request)
  await openNewChat(page)
  await expectGood(page)

  await say(page, '/create_complaint Ice machine bohat shor kar rahi hai.')
  const first = cards(page).first()
  await expect(first).toContainText('Ice machine bohat shor kar rahi hai.')
  await expect(first).toContainText('Not on your list')
  await expect(messages(page).getByText('Prepared a card to report the problem')).toBeVisible()
  await expectGood(page)
  await first.getByRole('button', { name: 'Don’t send it' }).click()
  await expect(first).toContainText('Nothing was reported.')

  // Another card, and now with the keyboard only.
  await say(
    page,
    '/create_complaint {"description": "Ice machine se dhuan", "how_bad": "safety_risk"}',
  )
  const second = cards(page).last()
  await expect(second).toContainText('call the local emergency number')
  await expectGood(page)
  await second.getByRole('button', { name: 'Send report' }).focus()
  await page.keyboard.press('Enter')
  await expect(second).toContainText('Our team has your report.')
  await expect(second).toContainText('Being checked')
  await expectGood(page)

  // The chat has the name of the complaint, and what happens arrives in it.
  const heading = page.getByRole('heading', { name: /^Complaint FO-/ })
  await expect(heading).toBeVisible()
  const address = page.url()
  await second.getByRole('link', { name: 'Open the complaint' }).click()
  await expect(page.getByRole('heading', { level: 1, name: /^FO-/ })).toBeVisible()
  await expect(page.getByText('Ice machine se dhuan').first()).toBeVisible()
  const id = new URL(page.url()).pathname.split('/').at(-1)!
  await page.getByRole('button', { name: 'Chat about this complaint' }).click()
  await expect(messages(page)).toBeVisible()
  expect(page.url()).toBe(address)
  await others.decide(id, 'complaint', 'request_changes', 'In which room is it?')
  await expect(
    messages(page).getByRole('group', { name: 'We have a question' }).first(),
  ).toBeVisible(LOOK)

  // One chat, one complaint.
  await say(page, '/create_complaint Fan bhi kharab hai.')
  await expect(
    messages(page).getByText('Could not prepare a card to report the problem'),
  ).toBeVisible()
  await expect(cards(page)).toHaveCount(2)
  await others.cancel(id)
})

test('a similar complaint is shown before the click', async ({ page, request }) => {
  const others = new Others(request)
  await openNewChat(page)
  const asked = { equipment: 'DEMO-PUMP-1', description: 'Pump se paani nikal raha hai' }
  const known = await others.report('The pump hums.', { asset: 'DEMO-PUMP-1' })
  await say(page, `/create_complaint ${JSON.stringify(asked)}`)
  // Nothing was prepared: the customer is asked first.
  await expect(messages(page).getByText(/I have tried it/)).toBeVisible()
  await expect(cards(page)).toHaveCount(0)

  // Other tests may have made more about this pump.
  const different = await others.similar('DEMO-PUMP-1')
  await say(page, `/create_complaint ${JSON.stringify({ ...asked, different_from: different })}`)
  const card = cards(page)
  const region = card.getByRole('region', { name: 'Is it one of these?' })
  await expect(region.getByRole('link', { name: known.display_reference })).toBeVisible()
  await expectGood(page)
  await card.getByRole('button', { name: 'It’s a different problem, send it' }).click()
  await expect(card).toContainText('Our team has your report.')
  await card.getByRole('link', { name: 'Open the complaint' }).click()
  await expect(page.getByRole('heading', { level: 1, name: /^FO-/ })).toBeVisible()
  await others.cancel(new URL(page.url()).pathname.split('/').at(-1)!)
  await others.cancel(known.complaint_id)
})

test('the form hands its text to the assistant', async ({ page }) => {
  await signInAs(page, 'Farah Malik')
  await page.getByRole('link', { name: 'Report a problem' }).click()
  await page.getByRole('textbox', { name: 'What is wrong?' }).fill('The ice machine is loud.')
  await page.getByRole('button', { name: 'Tell the assistant instead' }).click()
  await expect(page.getByRole('textbox', { name: 'Your message' })).toHaveValue(
    'The ice machine is loud.',
  )
  await expect(messages(page).getByRole('link', { name: 'use the form' })).toBeVisible()
  await expectGood(page)
})
