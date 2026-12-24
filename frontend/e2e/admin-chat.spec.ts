import { expect, test, type Page } from '@playwright/test'
import { Others } from './others'
import { expectAccessible, expectNoSidewaysScroll, signInAs } from './people'

/**
 * The exit criterion of Phase 8 in the real app, on a phone and on a desktop: an admin asks in a
 * general chat, gets the records, and acts with cards, without the chat of the complaint. No model
 * answers: the stand-in runs the real tools of the Admin Agent (backend/devtools/rehearsal.py).
 */

async function expectGood(page: Page) {
  await expectAccessible(page)
  await expectNoSidewaysScroll(page)
}

const title = (page: Page, name: string | RegExp) => page.getByRole('heading', { name })
const messages = (page: Page) => page.getByRole('region', { name: 'Messages' })
const box = (page: Page) => page.getByRole('textbox', { name: 'Your message' })
const navigation = (page: Page) => page.getByRole('navigation', { name: 'Main' })
const card = (page: Page, name: RegExp) => messages(page).getByRole('group', { name })

async function ask(page: Page, text: string) {
  await box(page).fill(text)
  await page.getByRole('button', { name: 'Send', exact: true }).click()
}

test('an admin asks and acts in a general chat', async ({ page, request }, info) => {
  const others = new Others(request)
  const { complaint_id: id, display_reference: reference } = await others.report(
    'The fan of the air conditioner rattles.',
  )
  await others.decide(id, 'complaint', 'approve')
  await others.waitFor(id, 'pending_assignment_approval')

  await signInAs(page, 'Demo Admin')
  await expect(title(page, 'Overview')).toBeVisible()
  await navigation(page).getByRole('link', { name: 'Assistant' }).click()
  await page.getByRole('button', { name: 'New chat' }).click()
  await expect(title(page, 'New chat')).toBeVisible()

  // What it finds comes from the records.
  await ask(page, '/list_unassigned_complaints')
  await expect(messages(page).getByText(new RegExp(`"reference": "${reference}"`))).toBeVisible()
  await expectGood(page)

  await ask(
    page,
    `/record_assignment_decision {"reference": "${reference}", "decision": "approve", "technician": "Amir Raza"}`,
  )
  const assign = card(page, new RegExp(`Assign a technician to complaint ${reference}`))
  await expect(assign).toContainText('Amir Raza')
  await expect(assign).toContainText('Only this button decides')
  await expectGood(page)
  await page.screenshot({ path: info.outputPath('assign-card.png'), fullPage: true })
  // Before the click nothing has changed.
  expect((await others.complaint(id)).status).toBe('pending_assignment_approval')
  await assign.getByRole('button', { name: 'Assign technician' }).click()
  await expect(assign.getByRole('button', { name: 'Assign technician' })).toHaveCount(0)
  await others.waitFor(id, 'assigned')

  await ask(page, `/change_complaint {"reference": "${reference}", "priority": "urgent"}`)
  const change = card(page, new RegExp(reference)).last()
  await expect(change).toContainText('Urgent (before: Normal)')
  await expectGood(page)
  await change.getByRole('button', { name: 'Save the change' }).click()
  await expect(change.getByRole('button', { name: 'Save the change' })).toHaveCount(0)
  await expect.poll(async () => (await others.complaint(id)).priority).toBe('urgent')
  await page.screenshot({ path: info.outputPath('after-the-clicks.png'), fullPage: true })

  // The complaint's own chat was never opened.
  await page.goto(`/admin/complaints/${id}`)
  await expect(title(page, new RegExp(`^${reference}`))).toBeVisible()
  await expect(page.getByRole('main')).toContainText('Amir Raza')
})
