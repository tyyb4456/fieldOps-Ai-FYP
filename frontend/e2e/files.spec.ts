import { expect, test, type Page, type TestInfo } from '@playwright/test'
import { expectAccessible, expectNoSidewaysScroll, signInAs } from './people'

/** Photos from a phone or a computer: saved after the report, seen by staff, never sideways. */

async function expectGood(page: Page) {
  await expectAccessible(page)
  await expectNoSidewaysScroll(page)
}

const title = (page: Page, name: string | RegExp) => page.getByRole('heading', { level: 1, name })
const unique = ({ project, retry }: TestInfo) => `${project.name}-${retry}-${Date.now() % 1e6}`
const UPLOAD = { timeout: 20_000 }

/**
 * Chooses files as a person would. The photo is drawn in the browser, so it is a real image,
 * and the other file only has the name of one.
 */
async function chooseFiles(page: Page, files: { name: string; photo: boolean }[]) {
  await page.getByTestId('choose-files').evaluate(async (input: HTMLInputElement, wanted) => {
    const chosen = new DataTransfer()
    for (const { name, photo } of wanted) {
      if (photo) {
        const canvas = document.createElement('canvas')
        canvas.width = 320
        canvas.height = 200
        const drawing = canvas.getContext('2d')!
        drawing.fillStyle = '#2563eb'
        drawing.fillRect(0, 0, 320, 200)
        const blob = await new Promise<Blob>((done) =>
          canvas.toBlob((made) => done(made!), 'image/png'),
        )
        chosen.items.add(new File([blob], name, { type: 'image/png' }))
      } else {
        chosen.items.add(new File(['not a photo at all'], name, { type: 'image/jpeg' }))
      }
    }
    input.files = chosen.files
    input.dispatchEvent(new Event('change', { bubbles: true }))
  }, files)
}

test('a photo goes with a new report, and a wrong file can be removed', async ({ page }, info) => {
  const tag = unique(info)
  await signInAs(page, 'Farah Malik')
  await page.getByRole('link', { name: 'Report a problem' }).click()
  await expect(title(page, 'Report a problem')).toBeVisible()

  await page.getByRole('radio', { name: /^My equipment is not on the list/ }).check()
  await page.getByRole('textbox', { name: 'What is wrong?' }).fill(`The fridge is warm ${tag}.`)
  await chooseFiles(page, [
    { name: `fridge ${tag}.png`, photo: true },
    { name: 'fake.jpg', photo: false },
  ])
  await expect(page.getByText('Waits to be sent')).toHaveCount(2)
  await expect(page.getByRole('img', { name: `Chosen photo fridge ${tag}.png` })).toBeVisible()
  await expectGood(page)
  await page.getByRole('button', { name: 'Send report' }).click()

  // The report is saved. The wrong file is refused by the server, and can be removed.
  await expect(page.getByText(/Some photos or files were not sent/)).toBeVisible(UPLOAD)
  await expect(page.getByText('1 of 2 sent.')).toBeVisible()
  await expectGood(page)
  await page.getByRole('button', { name: 'Remove fake.jpg' }).click()

  await expect(title(page, /^FO-/)).toBeVisible(UPLOAD)
  const files = page.getByRole('region', { name: 'Photos and files' })
  await expect(files.getByRole('img', { name: `Photo fridge ${tag}.png` })).toBeVisible(UPLOAD)
  await expect(files.getByText('fake.jpg')).toHaveCount(0)
  await expectGood(page)
  const reference = await title(page, /^FO-/).innerText()
  const address = page.url()

  // Staff see who sent it. The download carries the name and the real type.
  await page.getByRole('link', { name: 'Profile', exact: true }).click()
  await page.getByRole('main').getByRole('button', { name: 'Sign out' }).click()
  await expect(page.getByRole('heading', { name: 'Local sign-in' })).toBeVisible()
  await signInAs(page, 'Demo Admin')
  await expect(title(page, 'Overview')).toBeVisible()
  await page.goto(address.replace('/customer/', '/admin/'))
  await expect(title(page, reference)).toBeVisible()
  const seen = page.getByRole('region', { name: 'Photos and files' })
  await expect(seen.getByRole('img', { name: `Photo fridge ${tag}.png` })).toBeVisible(UPLOAD)
  await expect(seen.getByText(/From the customer · With the complaint/)).toBeVisible()
  const download = page.waitForEvent('download')
  await seen.getByRole('button', { name: `Save fridge ${tag}.png` }).click()
  expect((await download).suggestedFilename()).toBe(`fridge ${tag}.png`)
  await expectGood(page)
})

test('details with a photo are sent once the photo is there', async ({ page }, info) => {
  const tag = unique(info)
  await signInAs(page, 'Farah Malik')
  await page.getByRole('link', { name: 'Report a problem' }).click()
  await page.getByRole('radio', { name: /^My equipment is not on the list/ }).check()
  await page.getByRole('textbox', { name: 'What is wrong?' }).fill(`The door sticks ${tag}.`)
  await page.getByRole('button', { name: 'Send report' }).click()
  await expect(title(page, /^FO-/)).toBeVisible()
  await expect(page.getByText('No photos or files yet.')).toBeVisible()

  await page.getByRole('button', { name: 'Add details' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('textbox').fill('Here is the hinge.')
  await chooseFiles(page, [{ name: `hinge ${tag}.png`, photo: true }])
  await expect(dialog.getByText('1 of 1 sent.')).toBeVisible(UPLOAD)
  await expectGood(page)
  await dialog.getByRole('button', { name: 'Add details' }).click()

  await expect(page.getByText('Here is the hinge.')).toBeVisible()
  const files = page.getByRole('region', { name: 'Photos and files' })
  await expect(files.getByRole('img', { name: `Photo hinge ${tag}.png` })).toBeVisible(UPLOAD)
  await expect(files.getByText(/With added details/)).toBeVisible()
  await expectGood(page)
})

test('a PDF is opened only after its virus check, and a bad one is refused', async ({
  page,
}, info) => {
  const tag = unique(info)
  await signInAs(page, 'Farah Malik')
  await page.getByRole('link', { name: 'Report a problem' }).click()
  await page.getByRole('radio', { name: /^My equipment is not on the list/ }).check()
  await page.getByRole('textbox', { name: 'What is wrong?' }).fill(`The boiler is cold ${tag}.`)
  // The fake scanner of the demo calls these words a virus.
  await page.getByTestId('choose-files').evaluate((input: HTMLInputElement) => {
    const chosen = new DataTransfer()
    for (const [name, text] of [
      ['invoice.pdf', 'made up'],
      ['bad.pdf', 'FIELDOPS-TEST-VIRUS'],
    ]) {
      const content = `%PDF-1.4\n% ${text}\n%%EOF\n`
      chosen.items.add(new File([content], name!, { type: 'application/pdf' }))
    }
    input.files = chosen.files
    input.dispatchEvent(new Event('change', { bubbles: true }))
  })
  await page.getByRole('button', { name: 'Send report' }).click()

  // The complaint is there, whatever the check says.
  await expect(title(page, /^FO-/)).toBeVisible(UPLOAD)
  const files = page.getByRole('region', { name: 'Photos and files' })
  await expect(files.getByText('invoice.pdf')).toBeVisible()
  await expect(files.getByRole('button', { name: 'Save invoice.pdf' })).toBeVisible(UPLOAD)
  await expect(files.getByText(/the virus check found something/)).toBeVisible(UPLOAD)
  await expect(files.getByRole('button', { name: 'Save bad.pdf' })).toHaveCount(0)
  await expectGood(page)

  const download = page.waitForEvent('download')
  await files.getByRole('button', { name: 'Save invoice.pdf' }).click()
  expect((await download).suggestedFilename()).toBe('invoice.pdf')
})
