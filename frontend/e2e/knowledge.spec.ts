import { expect, test, type Browser, type Page, type TestInfo } from '@playwright/test'
import { expectAccessible, expectNoSidewaysScroll, signInAs } from './people'

/** Documents of the knowledge base: uploaded, checked by a worker in its own process, or refused. */

async function expectGood(page: Page) {
  await expectAccessible(page)
  await expectNoSidewaysScroll(page)
}

const title = (page: Page, name: string) =>
  page.getByRole('heading', { level: 1, name, exact: true })

/** A phone and a desktop share one database, and a failed test runs again. */
const unique = ({ project, retry }: TestInfo) => `${project.name}-${retry}-${Date.now() % 1e6}`

const WORKER = { timeout: 20_000 }

/** A real PDF of one page. With another text it is another file. */
function pdf(text: string) {
  const content = `BT /F1 12 Tf 72 720 Td (${text}) Tj ET`
  const objects = [
    '<</Type/Catalog/Pages 2 0 R>>',
    '<</Type/Pages/Kids[3 0 R]/Count 1>>',
    '<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>',
    `<</Length ${content.length}>>\nstream\n${content}\nendstream`,
    '<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>',
  ]
  let file = '%PDF-1.4\n'
  const places = objects.map((object, at) => {
    const place = file.length
    file += `${at + 1} 0 obj${object}endobj\n`
    return `${String(place).padStart(10, '0')} 00000 n \n`
  })
  const table = file.length
  return `${file}xref\n0 6\n0000000000 65535 f \n${places.join('')}trailer<</Size 6/Root 1 0 R>>\nstartxref\n${table}\n%%EOF\n`
}

const choose = (page: Page, name: string, content: string) =>
  page.getByLabel('PDF file').evaluate(
    (input: HTMLInputElement, file) => {
      const chosen = new DataTransfer()
      chosen.items.add(new File([file.content], file.name, { type: 'application/pdf' }))
      input.files = chosen.files
      input.dispatchEvent(new Event('change', { bubbles: true }))
    },
    { name, content },
  )

const upload = (page: Page) => page.getByRole('button', { name: 'Upload and check' }).click()

async function openForm(page: Page) {
  await signInAs(page, 'Demo Admin')
  await expect(title(page, 'Overview')).toBeVisible()
  await page.getByRole('link', { name: 'Knowledge' }).filter({ visible: true }).click()
  await expect(title(page, 'Knowledge')).toBeVisible()
  await expectGood(page)
  await page.getByRole('link', { name: 'Add document' }).click()
  await expect(title(page, 'Add a document')).toBeVisible()
}

test('a manual is uploaded, checked, and found in the list', async ({ page }, info) => {
  const tag = unique(info)
  const name = `Pump manual ${tag}`
  const file = pdf(`The pump ${tag} does not start. Check the power supply first.`)
  await openForm(page)
  await page.getByRole('button', { name: 'Add a model' }).click()
  await page.getByLabel('Manufacturer').fill('Acme')
  await page.getByLabel('Model', { exact: true }).fill(`P-${tag}`)
  await upload(page)
  await expect(page.getByText('Choose a file first.')).toBeVisible()
  await expectGood(page)

  await choose(page, 'pump.pdf', file)
  await page.getByLabel('Title').fill(name)
  await upload(page)
  await expect(title(page, name)).toBeVisible()
  const versions = page.getByRole('list', { name: 'Versions' })
  await expect(versions).toContainText('Ready to publish', WORKER)
  await expect(versions).toContainText('1 page')
  await expectGood(page)

  // The same file once more leads to this document.
  await page.getByRole('link', { name: 'Upload a new version' }).click()
  await choose(page, 'again.pdf', file)
  await upload(page)
  await expect(page.getByRole('alert')).toContainText('This file was uploaded before')
  await expectGood(page)
  await page.getByRole('link', { name: 'Show that document' }).click()
  await expect(title(page, name)).toBeVisible()

  await page.goto('/admin/knowledge')
  await page.getByRole('searchbox').fill(`p-${tag}`)
  await expect(page.getByRole('link', { name })).toBeVisible()
  await expectGood(page)
})

/** In a window of their own, while the admin goes on. */
async function technicianFinds(browser: Browser, name: string, words: string) {
  const context = await browser.newContext(test.info().project.use)
  const page = await context.newPage()
  await signInAs(page, 'Amir Raza')
  await expect(title(page, 'My jobs')).toBeVisible()
  await page.getByRole('link', { name: 'Knowledge' }).filter({ visible: true }).click()
  await expect(title(page, 'Knowledge')).toBeVisible()
  await expectGood(page)
  await page.getByRole('searchbox').fill(`E41 ${words}`)
  await page.getByRole('button', { name: 'Search' }).click()
  const result = page.getByRole('listitem').filter({ hasText: name })
  await expect(result).toContainText('Check the belt of the motor.')
  await expectGood(page)

  const file = page.waitForResponse(/\/file$/)
  await result.getByRole('link').click()
  await expect(title(page, name)).toBeVisible()
  expect((await file).status()).toBe(200)
  await expect(page.getByRole('button', { name: 'Open in a new tab' })).toBeVisible()
  await expectNoSidewaysScroll(page)

  // The assistant names it as its source.
  await page.getByRole('link', { name: 'Assistant' }).filter({ visible: true }).click()
  await page.getByRole('button', { name: 'New chat' }).click()
  // Beside the list, on a wide screen, it is not the main heading.
  await expect(page.getByRole('heading', { name: 'New chat', exact: true })).toBeVisible()
  await page
    .getByRole('textbox', { name: 'Your message' })
    .fill(`/search_technical_knowledge E41 ${words}`)
  await page.getByRole('button', { name: 'Send' }).click()
  const source = page.getByRole('list', { name: 'Sources' }).getByRole('link', { name })
  await expect(source).toBeVisible()
  await expectGood(page)
  await source.click()
  await expect(title(page, name)).toBeVisible()
  await context.close()
}

test('an admin looks at the text, publishes, replaces and revokes', async ({
  page,
  browser,
}, info) => {
  const tag = unique(info)
  const name = `Fan manual ${tag}`
  const add = async (code: string) => {
    await choose(page, 'fan.pdf', pdf(`The fan ${tag} shows ${code}. Check the belt of the motor.`))
    await upload(page)
  }
  await openForm(page)
  await page.getByLabel('Title').fill(name)
  await add('E41')
  await expect(title(page, name)).toBeVisible()
  const versions = page.getByRole('list', { name: 'Versions' })
  await expect(versions).toContainText('Ready to publish', WORKER)

  await page.getByRole('link', { name: 'Look at the text of Version 1' }).click()
  await expect(title(page, 'The text as it was read')).toBeVisible()
  await expect(page.getByRole('region', { name: 'Page 1' })).toContainText('shows E41')
  await page.getByRole('button', { name: 'Show the original' }).click()
  await expect(page.getByRole('button', { name: 'Open in a new tab' })).toBeVisible()
  await expectGood(page)
  await page.goBack()

  await page.getByRole('button', { name: 'Publish Version 1' }).click()
  await expectGood(page)
  await page.getByRole('dialog').getByRole('button', { name: 'Publish' }).click()
  await expect(versions).toContainText('This version counts.')
  await expectGood(page)
  await technicianFinds(browser, `${name}`, `fan ${tag}`)

  await page.getByRole('link', { name: 'Edit the details' }).click()
  await expect(title(page, 'Edit the details')).toBeVisible()
  await expectGood(page)
  await page.getByLabel('Title').fill(`${name}, new`)
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(title(page, `${name}, new`)).toBeVisible()

  await page.getByRole('link', { name: 'Upload a new version' }).click()
  await add('E42')
  await expect(versions.getByRole('listitem')).toHaveCount(2)
  await expect(versions).toContainText('Ready to publish', WORKER)
  await page.getByRole('button', { name: 'Publish Version 2' }).click()
  await expect(page.getByRole('dialog')).toContainText('Version 1 will not be found any more.')
  await page.getByRole('dialog').getByRole('button', { name: 'Publish' }).click()
  await expect(versions).toContainText('Replaced')

  await page.getByRole('button', { name: 'Revoke Version 2' }).click()
  await page.getByLabel('Why?').fill('The belt is wrong.')
  await expectGood(page)
  await page.getByRole('dialog').getByRole('button', { name: 'Revoke' }).click()
  await expect(versions).toContainText('Reason: The belt is wrong.')
  await expectGood(page)
  await page.getByRole('button', { name: 'Delete the file of Version 2' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete the file' }).click()
  await expect(versions).toContainText('The file was deleted.')
})

test('a scan and a virus are refused with their reason', async ({ page }, info) => {
  const tag = unique(info)
  await openForm(page)
  await choose(page, 'scan.pdf', pdf(tag))
  await page.getByLabel('Title').fill(`Scan ${tag}`)
  await upload(page)
  const versions = page.getByRole('list', { name: 'Versions' })
  await expect(versions).toContainText('This PDF is a scan', WORKER)
  await expectGood(page)

  await page.getByRole('link', { name: 'Upload a new version' }).click()
  // The fake scanner of the local app knows this one.
  await choose(page, 'bad.pdf', pdf(`FIELDOPS-TEST-VIRUS ${tag}`))
  await upload(page)
  await expect(versions).toContainText('The virus scanner found something', WORKER)
  await expect(versions.getByRole('listitem')).toHaveCount(2)
  await expectGood(page)
})
