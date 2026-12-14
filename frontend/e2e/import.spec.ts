import { expect, test, type Download, type Page, type TestInfo } from '@playwright/test'
import { expectAccessible, expectNoSidewaysScroll, signInAs } from './people'

/** From a template to saved records. The check and the apply run in the background. */

async function expectGood(page: Page) {
  await expectAccessible(page)
  await expectNoSidewaysScroll(page)
}

const title = (page: Page, name: string) =>
  page.getByRole('heading', { level: 1, name, exact: true })
const part = (page: Page, name: string | RegExp) => page.getByRole('region', { name })
const dialog = (page: Page) => page.getByRole('dialog')

/** A phone and a desktop share one database, and a failed test runs again. */
const unique = ({ project, retry }: TestInfo) => `${project.name}-${retry}-${Date.now() % 1e6}`

async function upload(page: Page, rows: string[]) {
  await page.getByLabel('Your CSV file').evaluate((input: HTMLInputElement, text) => {
    const chosen = new DataTransfer()
    chosen.items.add(new File([text], 'my file.csv', { type: 'text/csv' }))
    input.files = chosen.files
    input.dispatchEvent(new Event('change', { bubbles: true }))
  }, rows.join('\n'))
  await page.getByRole('button', { name: 'Upload and check' }).click()
}

/** What the browser has saved. */
const textOf = (page: Page, download: Download) =>
  page.evaluate(async (address) => (await fetch(address)).text(), download.url())

const WORKER = { timeout: 20_000 }

async function apply(page: Page, count: string) {
  await page.getByRole('button', { name: `Apply ${count}` }).click(WORKER)
  await dialog(page).getByRole('button', { name: 'Apply', exact: true }).click()
  await expect(part(page, `${count} applied`)).toBeVisible(WORKER)
}

async function openImport(page: Page) {
  await signInAs(page, 'Demo Admin')
  await expect(title(page, 'Overview')).toBeVisible()
  await page.goto('/admin/setup/import')
  await expect(title(page, 'Import')).toBeVisible()
}

test('shows what a file would change, and applies it', async ({ page }, info) => {
  const tag = unique(info).toUpperCase()
  await openImport(page)
  await expectGood(page)

  const template = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Download template' }).click()
  const file = await template
  expect(file.suggestedFilename()).toBe('skills.csv')
  expect(await textOf(page, file)).toContain('code,name,description,active')

  // A file that does not fit is refused at once.
  await upload(page, ['name', 'Welding'])
  await expect(page.getByRole('alert')).toContainText('These columns are missing: code.')
  await expectGood(page)

  await upload(page, ['code,name', `W-${tag},Welding ${tag}`])
  await expect(title(page, 'Import: Skills')).toBeVisible()
  await expect(part(page, 'Look at the changes and apply them')).toBeVisible(WORKER)
  await expectGood(page)
  await apply(page, '1 row')
  await expectGood(page)
  await page.getByRole('link', { name: 'Show skills' }).click()
  await page.getByRole('searchbox').fill(tag)
  await expect(page.getByText(`Welding ${tag}`, { exact: true })).toBeVisible()
})

test('leaves out a row with an error, until it is corrected', async ({ page }, info) => {
  const tag = unique(info).toUpperCase()
  await openImport(page)
  const header = 'code,name,active'
  await upload(page, [header, `V-${tag},Valves ${tag},yes`, `G-${tag},Gas ${tag},maybe`])
  const rows = page.getByRole('list', { name: 'Rows of the file' })
  await expect(rows).toContainText('Write yes or no.', WORKER)
  await expectGood(page)
  await apply(page, '1 row')
  await expect(part(page, '1 row applied')).toContainText('1 row with errors was left out')

  const errors = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Download the rows with errors' }).click()
  const wrong = await textOf(page, await errors)
  expect(wrong).toContain('INVALID_VALUE')
  await page.goto('/admin/setup/import')
  await upload(page, [wrong.replace('maybe', 'yes')])
  await apply(page, '1 row')
  await expect(part(page, '1 row applied')).not.toContainText('left out')
})

test('cancels an import, and nobody is invited by one', async ({ page }, info) => {
  const tag = unique(info)
  const row = `T-${tag},Robin ${tag},robin-${tag}@example.com`
  await signInAs(page, 'Demo Admin')
  await expect(title(page, 'Overview')).toBeVisible()
  await page.goto('/admin/setup/import?type=technicians')
  await upload(page, ['employee_ref,name,email', row])
  await page.getByRole('button', { name: 'Apply 1 row' }).waitFor(WORKER)
  await page.getByRole('button', { name: 'Cancel import' }).click()
  await dialog(page).getByRole('button', { name: 'Cancel import' }).click()
  await expect(part(page, 'It was cancelled')).toBeVisible()
  await expectGood(page)

  await page.getByRole('link', { name: 'Upload a file' }).click()
  await upload(page, ['employee_ref,name,email', row])
  await apply(page, '1 row')
  await page
    .getByRole('region', { name: '1 row applied' })
    .getByRole('link', { name: 'Invitations' })
    .click()
  await page.getByRole('searchbox').fill(tag)
  const people = page.getByRole('list', { name: 'Invitations' })
  await expect(people.getByRole('listitem')).toHaveCount(1)
  await expect(people).toContainText('Not invited yet')
})
