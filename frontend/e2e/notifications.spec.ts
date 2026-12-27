import { expect, test, type Page } from '@playwright/test'
import { Others } from './others'
import { expectAccessible, expectNoSidewaysScroll, signInAs } from './people'

/** The tests share one database, so there may be more notifications than those of a test. */

/** The bell looks every thirty seconds. */
const LOOK = { timeout: 45_000 }

const bell = (page: Page) => page.getByRole('banner').getByRole('link', { name: /^Notifications/ })
/** The notifications about one complaint or job. */
const about = (page: Page, reference: string) =>
  page
    .getByRole('list', { name: 'Your notifications' })
    .getByRole('listitem')
    .filter({ has: page.getByText(new RegExp(`^${reference} `)) })

async function openBell(page: Page) {
  await bell(page).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Notifications' })).toBeVisible()
  await expect(page.getByRole('list', { name: 'Your notifications' })).toBeVisible()
}

async function expectGood(page: Page) {
  await expectAccessible(page)
  await expectNoSidewaysScroll(page)
}

test('a customer hears of their complaint and opens it', async ({ page, request }) => {
  test.setTimeout(120_000)
  const others = new Others(request)
  const { complaint_id: id, display_reference } = await others.report('The room is hot.')
  await others.startWork(id)
  await signInAs(page, 'Farah Malik')
  await expect(bell(page)).toHaveAccessibleName(/^Notifications \d+\+? unread$/)
  await openBell(page)
  const mine = about(page, display_reference)
  await expect(mine).toContainText([
    'The work has started',
    'A technician was assigned',
    'We accepted your complaint',
  ])
  await expectGood(page)

  await page.getByRole('button', { name: 'Mark all as read' }).click()
  await expect(bell(page)).toHaveAccessibleName('Notifications')
  await expectGood(page)

  // It arrives without a reload.
  await others.finishWork(id)
  await expect(bell(page)).toHaveAccessibleName('Notifications 1 unread', LOOK)
  await mine.first().getByRole('link', { name: 'New: The work is finished. Is it fixed?' }).click()
  await expect(page).toHaveURL(`/customer/complaints/${id}`)
  await expect(bell(page)).toHaveAccessibleName('Notifications')
  await others.confirm(id)
})

test('an admin opens the review, and the job is gone for the technician', async ({
  page,
  request,
}) => {
  const others = new Others(request)
  const { complaint_id: id, display_reference } = await others.report('It is loud.')
  await signInAs(page, 'Demo Admin')
  await openBell(page)
  await about(page, display_reference).getByRole('link', { name: 'New complaint' }).click()
  await expect(page).toHaveURL(/\/admin\/reviews\/[0-9a-f-]+$/)
  await expect(page.getByText('It is loud.').first()).toBeVisible()
  await expectGood(page)

  await others.startWork(id)
  const job = (await others.complaint(id)).work_orders.at(-1)!.display_reference
  await others.cancel(id)
  await page.context().clearCookies()
  await page.evaluate(() => {
    localStorage.clear()
    sessionStorage.clear()
  })
  await signInAs(page, 'Amir Raza')
  await openBell(page)
  const mine = about(page, job)
  await expect(mine).toContainText(['Your job was cancelled', 'You have a new job'])
  await expect(mine.getByRole('link')).toHaveCount(0)
  await expectGood(page)
})

test('the bell fits next to the roles of a person', async ({ page }) => {
  await signInAs(page, 'Maya Lind')
  await page.getByRole('button', { name: /^FieldOps AI Demo(?! Two)/ }).click()
  await expect(page.getByRole('navigation', { name: 'Switch role' })).toBeVisible()
  await expect(bell(page)).toBeVisible()
  for (const width of [320, 360, 412]) {
    await page.setViewportSize({ width, height: 740 })
    await expectNoSidewaysScroll(page)
  }
  await expect(page.getByRole('banner').getByText('FieldOps AI', { exact: true })).toBeVisible()
})
