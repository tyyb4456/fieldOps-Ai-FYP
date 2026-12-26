import { expect, test, type Page } from '@playwright/test'
import { Others } from './others'
import { expectAccessible, expectNoSidewaysScroll, signInAs } from './people'

/** The chat on a phone and on a desktop. A stand-in answers: it looks one thing up. */

async function expectGood(page: Page) {
  await expectAccessible(page)
  await expectNoSidewaysScroll(page)
}

const title = (page: Page, name: string | RegExp) => page.getByRole('heading', { name })
const messages = (page: Page) => page.getByRole('region', { name: 'Messages' })
const box = (page: Page) => page.getByRole('textbox', { name: 'Your message' })
const navigation = (page: Page) => page.getByRole('navigation', { name: 'Main' })

async function ask(page: Page, text: string) {
  await box(page).fill(text)
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(messages(page).getByText(text)).toBeVisible()
}

/** The text in a whole stream, as the server wrote it. */
const textOf = (stream: string) =>
  [...stream.matchAll(/^data: (.*)$/gm)]
    .map(([, data]) => (JSON.parse(data!) as { delta?: string }).delta ?? '')
    .join('')

/** The whole answer, once. */
async function expectAnswer(page: Page, text: string | RegExp) {
  await expect(messages(page).getByText(text)).toHaveCount(1)
  await expect(messages(page).getByText(/I am only a stand-in/)).toHaveCount(1)
  await expect(page.getByRole('button', { name: 'Send', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Stop' })).toBeHidden()
}

test('a customer chats about a complaint and finds the chat again', async ({
  page,
  request,
  isMobile,
}) => {
  const others = new Others(request)
  const { complaint_id: id, display_reference: reference } = await others.report('It hums.')
  await signInAs(page, 'Farah Malik')
  await expect(title(page, 'Home')).toBeVisible()
  await page.goto(`/customer/complaints/${id}`)
  await page.getByRole('button', { name: 'Chat about this complaint' }).click()

  await expect(title(page, `Complaint ${reference}`)).toBeVisible()
  await expect(page.getByText('There are no messages yet.')).toBeVisible()
  if (isMobile) await expect(navigation(page)).toBeHidden()
  else await expect(navigation(page)).toBeVisible()
  await expectGood(page)

  await ask(page, 'What happens now?')
  await expect(box(page)).toHaveValue('')
  await expectAnswer(page, new RegExp(`Complaint ${reference} has the status`))
  await expect(messages(page).getByText('Looked up the complaint')).toBeVisible()
  await expect(box(page)).toBeInViewport({ ratio: 1 })
  await expectGood(page)

  // What was said is at the server, and what was not sent is not.
  await page.reload()
  await expect(messages(page).getByText('What happens now?')).toHaveCount(1)
  await expectAnswer(page, new RegExp(`Complaint ${reference} has the status`))

  // The same chat again, also from the list.
  await page.getByRole('link', { name: `Open complaint ${reference}` }).click()
  await page.getByRole('button', { name: 'Chat about this complaint' }).click()
  await expect(messages(page).getByText('What happens now?')).toBeVisible()
  await box(page).fill('A thought')
  if (isMobile) await page.getByRole('link', { name: 'Back to Conversations' }).click()
  else await navigation(page).getByRole('link', { name: 'Conversations' }).click()
  await page.getByRole('searchbox').fill(reference)
  const item = page.getByRole('link', { name: `Complaint ${reference}`, exact: true })
  await expect(item).toHaveCount(1)
  await expect(page.getByRole('list', { name: 'Your chats' }).getByRole('listitem')).toHaveCount(1)
  await expectGood(page)
  await item.click()
  await expect(box(page)).toHaveValue('A thought')

  await others.decide(id, 'complaint', 'reject', 'This was only a test.')
})

test('an admin gets the whole answer over a broken connection, and names the chat', async ({
  page,
  isMobile,
}) => {
  const name = `Morning ${Date.now()}`
  await signInAs(page, 'Demo Admin')
  await expect(title(page, 'Overview')).toBeVisible()
  await navigation(page).getByRole('link', { name: 'Assistant' }).click()
  await expect(title(page, 'Assistant')).toBeVisible()
  await expectGood(page)
  await page.getByRole('button', { name: 'New chat' }).click()
  await expect(title(page, 'New chat')).toBeVisible()

  // The connection ends in the middle of the tenth event. The rest has to come from the server.
  let sent = ''
  const resumed: (string | undefined)[] = []
  page.on('request', (one) => {
    if (one.url().endsWith('/events')) resumed.push(one.headers()['last-event-id'])
  })
  await page.route('**/api/v1/conversations/*/messages', async (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    const response = await route.fetch()
    const body = await response.text()
    sent = textOf(body)
    return route.fulfill({ response, body: body.slice(0, body.indexOf('id: 10') - 10) })
  })
  await ask(page, 'How does it look today?')
  await expectAnswer(
    page,
    /I am only a stand-in, because the assistant is not ready yet\. .*There (are|is) \d+ open complaint/s,
  )
  // The saved message can be there before the app connects again. What is read out comes only
  // from the two parts of the stream.
  await expect.poll(() => resumed).toEqual(['9'])
  expect(sent).toContain('I am only a stand-in')
  await expect(page.getByRole('status', { name: 'News in this chat' })).toHaveText(sent)
  await page.unrouteAll()
  // The beginning of the first message became the name.
  await expect(title(page, 'How does it look today?')).toBeVisible()

  await page.getByRole('button', { name: 'Rename' }).click()
  await expectGood(page)
  await page.getByRole('textbox', { name: 'Name' }).fill(name)
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(title(page, name)).toBeVisible()
  await expect(page.getByRole('dialog')).toBeHidden()

  if (!isMobile) {
    // Beside each other, and the other chat opens without leaving the list.
    await expect(page.getByRole('link', { name })).toHaveAttribute('aria-current', 'page')
    await box(page).fill('One')
    await box(page).press('Shift+Enter')
    await box(page).pressSequentially('two')
    await box(page).press('Enter')
    await expect(messages(page).getByText('One two')).toBeVisible()
    await expect(messages(page).getByText('Looked up the current numbers')).toHaveCount(2)
  }
  await expectGood(page)

  if (isMobile) {
    await page.getByRole('link', { name: 'Back to Assistant' }).click()
    await expect(page.getByRole('link', { name })).toBeVisible()
    // At the bottom there is no room for it.
    await expect(navigation(page).getByRole('link', { name: 'Profile' })).toBeHidden()
    await page.getByRole('banner').getByRole('link', { name: 'Profile' }).click()
    await expect(title(page, 'Profile')).toBeVisible()
    await expectGood(page)
  }
})

test('a technician asks about a job, and can only read after losing it', async ({
  page,
  request,
}) => {
  const others = new Others(request)
  const { complaint_id: id } = await others.report('It drips again.')
  await others.startWork(id)
  const { work_orders } = await others.complaint(id)
  const { work_order_id, display_reference: reference } = work_orders.at(-1)!
  await signInAs(page, 'Amir Raza')
  await expect(title(page, 'My jobs')).toBeVisible()
  await page.goto(`/technician/jobs/${work_order_id}`)
  await page.getByRole('button', { name: 'Ask about this job' }).click()
  await expect(title(page, `Job ${reference}`)).toBeVisible()

  await ask(page, 'What is it about?')
  await expectAnswer(page, new RegExp(`Job ${reference} has the status`))
  await expectGood(page)

  await others.cancel(id)
  await page.reload()
  await expect(
    page.getByText('You can read this chat, but not write in it any more.'),
  ).toBeVisible()
  await expect(messages(page).getByText('What is it about?')).toBeVisible()
  await expect(box(page)).toBeHidden()
  await expect(page.getByRole('link', { name: `Open job ${reference}` })).toHaveCount(0)
  await expectGood(page)
})

test('a technician asks the assistant for their jobs, one job, the manuals, and to write down', async ({
  page,
  request,
}) => {
  const others = new Others(request)
  const { complaint_id: id } = await others.report('The belt squeaks.')
  await others.startWork(id)
  const { work_orders } = await others.complaint(id)
  const { work_order_id, display_reference: reference } = work_orders.at(-1)!
  await signInAs(page, 'Amir Raza')
  await expect(title(page, 'My jobs')).toBeVisible()
  await page.goto(`/technician/jobs/${work_order_id}`)
  await page.getByRole('button', { name: 'Ask about this job' }).click()
  await expect(title(page, `Job ${reference}`)).toBeVisible()

  await ask(page, '/get_work_order_details')
  await expect(messages(page).getByText('Looked up the job')).toBeVisible()
  await expect(messages(page).getByText(/The belt squeaks\./)).toBeVisible()
  await ask(page, '/get_my_schedule')
  await expect(messages(page).getByText('Looked up your schedule')).toBeVisible()
  await ask(page, '/search_technical_knowledge E4 on a pump')
  await expect(messages(page).getByText('Looked for technical knowledge')).toBeVisible()
  await expect(messages(page).getByText(/no relevant approved knowledge found/)).toBeVisible()
  await ask(page, '/record_technician_observation The belt is worn.')
  await expect(messages(page).getByText('Wrote it down')).toBeVisible()
  await ask(page, '/record_parts_used Belt 8 mm')
  await expect(messages(page).getByText('Wrote down the parts')).toBeVisible()
  await expectGood(page)
  await page.goto(`/technician/jobs/${work_order_id}`)
  const written = page.getByRole('region', { name: 'During the work' })
  await expect(written).toContainText('Seen: The belt is worn.')
  await expect(written).toContainText('Part used: Belt 8 mm')
  // An open job would count for the other tests.
  await others.cancel(id)
})
