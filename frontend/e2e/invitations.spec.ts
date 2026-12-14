import { expect, test, type Page, type TestInfo } from '@playwright/test'
import { expectAccessible, expectNoSidewaysScroll, signInAs } from './people'

/** From adding a person to their first sign-in. The local Clerk sends no emails. */

async function expectGood(page: Page) {
  await expectAccessible(page)
  await expectNoSidewaysScroll(page)
}

const title = (page: Page, name: string) =>
  page.getByRole('heading', { level: 1, name, exact: true })
const dialog = (page: Page) => page.getByRole('dialog')
const inDialog = (page: Page, name: string) =>
  dialog(page).getByRole('button', { name, exact: true })
const row = (page: Page, name: string) =>
  page.getByRole('list', { name: 'Invitations' }).getByRole('listitem').filter({ hasText: name })

/** A phone and a desktop share one database, and a failed test runs again. */
const unique = ({ project, retry }: TestInfo) => `${project.name}-${retry}-${Date.now() % 1e6}`

async function addTechnician(page: Page, name: string, email: string) {
  await page.goto('/admin/setup/technicians')
  await page.getByRole('button', { name: 'Add technician' }).click()
  await dialog(page).getByLabel('Name').fill(name)
  await dialog(page).getByLabel('Email').fill(email)
  await dialog(page).getByLabel('Employee reference').fill(email.split('@')[0]!)
  await inDialog(page, 'Add').click()
  await expect(title(page, name)).toBeVisible()
}

async function startAsAdmin(page: Page) {
  await signInAs(page, 'Demo Admin')
  await expect(title(page, 'Overview')).toBeVisible()
}

/** Another tab, with nobody signed in. */
async function signInElsewhere(page: Page, name: string) {
  const other = await page.context().newPage()
  await signInAs(other, name)
  return other
}

test('invites several people at once, and one of them signs in', async ({ page }, info) => {
  const tag = unique(info)
  await startAsAdmin(page)
  await addTechnician(page, `Robin ${tag}`, `robin-${tag}@example.com`)
  await addTechnician(page, `Noor ${tag}`, `noor-${tag}@refused.example.com`)

  await page.goto('/admin/setup')
  await page
    .getByRole('region', { name: 'Worth a look' })
    .getByRole('link', { name: /not invited to sign in yet$/ })
    .click()
  await expect(title(page, 'Invitations')).toBeVisible()
  await expect(page).toHaveURL(/status=not_sent/)
  await page.getByLabel('Show').selectOption('Not signed in yet')
  await page.getByRole('searchbox').fill(tag)
  await expect(row(page, tag)).toHaveCount(2)
  await expectGood(page)

  await page.getByRole('checkbox', { name: `Select Robin ${tag}` }).check()
  await expect(page.getByText('1 selected')).toBeVisible()
  await page.getByRole('button', { name: 'Select all 2' }).click()
  await expect(page.getByText('2 selected')).toBeVisible()
  await expectGood(page)
  await page.getByRole('button', { name: 'Invite selected' }).click()
  await expectGood(page)
  await inDialog(page, 'Send invitations').click()
  await expect(page.getByText('2 people get an invitation.')).toBeVisible()

  // The page finds out by itself what happened to the emails.
  await expect(row(page, `Robin ${tag}`)).toContainText('The link works until', { timeout: 15_000 })
  await expect(row(page, `Noor ${tag}`)).toContainText('did not accept this email address', {
    timeout: 15_000,
  })
  await expect(page.getByText('Select the people to invite.')).toBeVisible()
  await expectGood(page)

  const other = await signInElsewhere(page, `Robin ${tag}`)
  await expect(title(other, 'My jobs')).toBeVisible()
  await other.close()

  await page.reload()
  await expect(row(page, `Noor ${tag}`)).toBeVisible()
  await expect(row(page, `Robin ${tag}`)).toHaveCount(0)
  await page.getByLabel('Show').selectOption('Can sign in')
  await expect(row(page, `Robin ${tag}`)).toBeVisible()
  await expectGood(page)
})

test('sends an invitation again, and withdraws it', async ({ page }, info) => {
  const tag = unique(info)
  const name = `Kim ${tag}`
  await startAsAdmin(page)
  await page.goto('/admin/setup/customers')
  await page.getByRole('button', { name: 'Add customer' }).click()
  await dialog(page).getByLabel('Name').fill(`Quay ${tag}`)
  await dialog(page).getByLabel('Account reference').fill(`Q-${tag}`)
  await inDialog(page, 'Add').click()
  await expect(title(page, `Quay ${tag}`)).toBeVisible()
  await page.getByRole('button', { name: 'Add contact person' }).click()
  await dialog(page).getByLabel('Name').fill(name)
  await dialog(page).getByLabel('Email').fill(`kim-${tag}@example.com`)
  await inDialog(page, 'Add').click()

  const people = page.getByRole('list', { name: 'Contact people' })
  await page.getByRole('button', { name: `Invite: ${name}` }).click()
  await expectGood(page)
  await inDialog(page, 'Send invitation').click()
  await expect(people).toContainText('The link works until', { timeout: 15_000 })
  await expectGood(page)

  await page.getByRole('button', { name: `Send again: ${name}` }).click()
  await inDialog(page, 'Send again').click()
  await expect(dialog(page)).toHaveCount(0)
  const withdraw = page.getByRole('button', { name: `Withdraw: ${name}` })
  await expect(people).toContainText('The link works until', { timeout: 15_000 })

  await withdraw.click()
  await expectGood(page)
  await inDialog(page, 'Withdraw').click()
  await expect(people).toContainText('Invitation withdrawn')
  await expect(page.getByRole('button', { name: `Invite: ${name}` })).toBeVisible()

  // Nobody can sign in with it any more.
  const other = await page.context().newPage()
  await other.goto('/')
  await expect(other.getByRole('button', { name: /^Demo Admin/ })).toBeVisible()
  await expect(other.getByRole('button', { name: new RegExp(`^${name}`) })).toHaveCount(0)
  await other.close()
})
