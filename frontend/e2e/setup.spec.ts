import { expect, test, type Page, type TestInfo } from '@playwright/test'
import { Others } from './others'
import { expectAccessible, expectNoSidewaysScroll, signInAs } from './people'

/** The setup data of an organization, from the first skill to a job that somebody can take. */

async function expectGood(page: Page) {
  await expectAccessible(page)
  await expectNoSidewaysScroll(page)
}

const title = (page: Page, name: string) =>
  page.getByRole('heading', { level: 1, name, exact: true })
const dialog = (page: Page) => page.getByRole('dialog')
const inDialog = (page: Page, name: string) =>
  dialog(page).getByRole('button', { name, exact: true })
const region = (page: Page, name: string) => page.getByRole('region', { name, exact: true })

/** A phone and a desktop share one database, and a failed test runs again. */
const unique = ({ project, retry }: TestInfo) => `${project.name}-${retry}-${Date.now() % 1e6}`

async function openSetup(page: Page) {
  await signInAs(page, 'Demo Admin')
  await page.getByRole('link', { name: 'Setup', exact: true }).click()
  await expect(title(page, 'Setup')).toBeVisible()
}

async function open(page: Page, list: string) {
  await page.goto('/admin/setup')
  // "4 Equipment" and not "3 Equipment types". Customers have a second number.
  const name = new RegExp(`^\\d+ ${list}( \\d|$)`)
  await region(page, 'Your data').getByRole('link', { name }).click()
  await expect(title(page, list)).toBeVisible()
}

async function addEntry(page: Page, button: string, name: string, code: string) {
  await page.getByRole('button', { name: button }).click()
  await dialog(page).getByLabel('Name').fill(name)
  await dialog(page).getByLabel('Code').fill(code)
  await expectGood(page)
  await inDialog(page, 'Add').click()
  await expect(dialog(page)).toHaveCount(0)
  await expect(page.getByText(name, { exact: true })).toBeVisible()
}

test('adds a skill, a region and an equipment type', async ({ page }, info) => {
  const tag = unique(info)
  const code = tag.toUpperCase()
  await openSetup(page)
  await expect(region(page, 'Ready for assignments')).toBeVisible()
  await expectGood(page)

  await open(page, 'Skills')
  await expectGood(page)
  await addEntry(page, 'Add skill', `Welding ${tag}`, `S-${code}`)
  await open(page, 'Regions')
  await addEntry(page, 'Add region', `Harbour ${tag}`, `R-${code}`)
  await open(page, 'Equipment types')
  await addEntry(page, 'Add equipment type', `Crane ${tag}`, `T-${code}`)
  await page.getByRole('button', { name: `Skills of Crane ${tag}` }).click()
  await dialog(page)
    .getByRole('button', { name: `Welding ${tag}: not needed` })
    .click()
  await expect(dialog(page).getByRole('button', { name: `Welding ${tag}: required` })).toBeVisible()
  await expectGood(page)
  await inDialog(page, 'Save').click()
  await expect(page.getByText(`Needs Welding ${tag}`)).toBeVisible()
})

test('adds a technician, and switches them off', async ({ page }, info) => {
  const tag = unique(info)
  await openSetup(page)
  await open(page, 'Technicians')
  await expectGood(page)
  await page.getByRole('button', { name: 'Add technician' }).click()
  await dialog(page).getByLabel('Name').fill(`Robin ${tag}`)
  await dialog(page).getByLabel('Email').fill(`robin-${tag}@example.com`)
  await dialog(page).getByLabel('Employee reference').fill(`E-${tag}`)
  await expectGood(page)
  await inDialog(page, 'Add').click()
  await expect(title(page, `Robin ${tag}`)).toBeVisible()
  await expect(page.getByText('Not invited yet')).toBeVisible()
  await expect(page.getByText('No work hours', { exact: true })).toBeVisible()
  await expectGood(page)

  await page.getByRole('button', { name: 'Change the skills' }).click()
  await dialog(page).getByLabel('Add a skill').selectOption('Electrical work')
  await dialog(page).getByLabel('Level of Electrical work').selectOption('expert')
  await expectGood(page)
  await inDialog(page, 'Save').click()
  await expect(region(page, 'Skills')).toContainText('Electrical workexpert')

  await page.getByRole('button', { name: 'Change the regions' }).click()
  await dialog(page).getByRole('checkbox', { name: 'North district' }).check()
  await expectGood(page)
  await inDialog(page, 'Save').click()
  await expect(region(page, 'Regions')).toContainText('North district')

  await page.getByRole('button', { name: 'Change the work hours' }).click()
  await dialog(page).getByRole('button', { name: 'Add hours on Monday' }).click()
  await dialog(page).getByLabel('Monday: from').fill('22:00')
  await dialog(page).getByLabel('Monday: until').fill('06:00')
  await expect(dialog(page).getByText('Ends the next day')).toBeVisible()
  await expectGood(page)
  // Nothing sticks out of the dialog either.
  expect(await dialog(page).evaluate((one) => one.scrollWidth - one.clientWidth)).toBe(0)
  await inDialog(page, 'Save').click()
  await expect(region(page, 'Work hours')).toContainText('Monday22:00 – 06:00 (next day)')
  await expect(page.getByText('No work hours', { exact: true })).toHaveCount(0)

  await page.getByRole('button', { name: 'Switch off technician' }).click()
  await inDialog(page, 'Switch off').click()
  await expect(page.getByRole('button', { name: 'Switch on again' })).toBeVisible()
})

test('adds a customer with a contact person and equipment', async ({ page }, info) => {
  const tag = unique(info)
  await openSetup(page)
  await open(page, 'Customers')
  await expectGood(page)
  await page.getByRole('button', { name: 'Add customer' }).click()
  await dialog(page).getByLabel('Name').fill(`Dock ${tag}`)
  await dialog(page).getByLabel('Account reference').fill(`C-${tag}`)
  await expectGood(page)
  await inDialog(page, 'Add').click()
  await expect(title(page, `Dock ${tag}`)).toBeVisible()
  await page.getByRole('button', { name: 'Add contact person' }).click()
  await dialog(page).getByLabel('Name').fill(`Kim ${tag}`)
  await dialog(page).getByLabel('Email').fill(`kim-${tag}@example.com`)
  await inDialog(page, 'Add').click()
  await expect(region(page, 'Contact people')).toContainText(`Kim ${tag}`)
  await page.getByRole('button', { name: 'Add equipment' }).click()
  await dialog(page).getByLabel('Type').selectOption('Water pump')
  await dialog(page).getByLabel('Region').selectOption('North district')
  await dialog(page).getByLabel('Reference').fill(`A-${tag}`)
  await expectGood(page)
  await inDialog(page, 'Add').click()
  const equipment = page.getByRole('link', { name: `Water pump · A-${tag}` })
  await expect(equipment).toBeVisible()
  await expectGood(page)

  await equipment.click()
  await expect(title(page, `Water pump · A-${tag}`)).toBeVisible()
  await expectGood(page)
  await page.getByRole('button', { name: 'Retire equipment' }).click()
  await dialog(page).getByLabel('Why?').fill('This was only a test.')
  await expectGood(page)
  await inDialog(page, 'Retire').click()
  await expect(page.getByRole('button', { name: 'Bring back' })).toBeVisible()
})

test('opens what an issue means, and finds equipment', async ({ page }) => {
  await openSetup(page)
  await region(page, 'Worth a look')
    .getByRole('link', { name: /a skill that ends soon or has ended$/ })
    .click()
  await expect(title(page, 'Technicians')).toBeVisible()
  await expect(page).toHaveURL(/warning=skill_expiring/)
  await expect(page.getByRole('link', { name: 'Bilal Ahmed' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Amir Raza' })).toHaveCount(0)

  await open(page, 'Equipment')
  await page.getByRole('button', { name: 'Customer: All' }).click()
  await dialog(page).getByRole('searchbox').fill('City')
  await dialog(page)
    .getByRole('radio', { name: /^City Clinic/ })
    .check()
  await expectGood(page)
  await inDialog(page, 'Show').click()
  await expect(page.getByRole('link', { name: /DEMO-GEN-1/ })).toBeVisible()
  await expect(page.getByRole('link', { name: /DEMO-PUMP-1/ })).toHaveCount(0)
  await expectGood(page)
})

test('a technician with an open job cannot be switched off', async ({ page, request }) => {
  const others = new Others(request)
  const { complaint_id: id } = await others.report('The fan is loud.')
  await others.startWork(id)
  const job = (await others.complaint(id)).work_orders[0]!.display_reference

  await openSetup(page)
  await open(page, 'Technicians')
  await page.getByRole('link', { name: 'Amir Raza' }).click()
  await expect(region(page, 'Switch off')).toContainText(job)
  await expect(page.getByRole('button', { name: 'Switch off technician' })).toHaveCount(0)
  await expectGood(page)

  await others.sendReport(id)
  await others.decide(id, 'report', 'approve')
  await others.waitFor(id, 'awaiting_customer_confirmation')
  await others.confirm(id)
})

test('changes which skills a job needs', async ({ page, request }) => {
  const others = new Others(request)
  const { complaint_id: id } = await others.report('It blows warm air.')
  await others.decide(id, 'complaint', 'approve')
  await others.waitFor(id, 'pending_assignment_approval')

  await signInAs(page, 'Demo Admin')
  await expect(title(page, 'Overview')).toBeVisible()
  await page.goto(`/admin/complaints/${id}`)
  await page.getByRole('link', { name: 'Choose a technician' }).click()
  await expect(page.getByRole('button', { name: 'Choose Amir Raza' })).toBeVisible()
  await page.getByRole('button', { name: 'Edit required skills' }).click()
  await dialog(page).getByRole('button', { name: 'Pumps: not needed' }).click()
  await expectGood(page)
  await inDialog(page, 'Save').click()

  // Amir Raza cannot repair pumps. The page finds the new list by itself.
  await expect(page.getByText(/^The skills were saved/)).toBeVisible()
  await expect(region(page, 'Who cannot do it')).toContainText('Amir Raza')
  await expect(page.getByRole('button', { name: 'Choose Amir Raza' })).toHaveCount(0)
  await expectGood(page)

  await page.getByRole('button', { name: 'Edit required skills' }).click()
  await dialog(page).getByRole('button', { name: 'Pumps: required' }).click()
  await dialog(page).getByRole('button', { name: 'Pumps: good to have' }).click()
  await inDialog(page, 'Save').click()
  await expect(page.getByRole('button', { name: 'Choose Amir Raza' })).toBeVisible()
  await others.cancel(id)
})

test('a technician adds time off and cancels it', async ({ page }, info) => {
  // In another time zone than the organization. Every run has its own month.
  const month = String(1 + info.retry + (info.project.name === 'phone' ? 0 : 6)).padStart(2, '0')
  const name = new Date(`2028-${month}-01`).toLocaleDateString('en-GB', {
    month: 'short',
    timeZone: 'UTC',
  })
  await signInAs(page, 'Deniz Kaya')
  await page.getByRole('link', { name: 'Profile', exact: true }).click()
  await expect(page.getByText('Times are on the clock of Europe/Istanbul.')).toBeVisible()
  await expectGood(page)

  await page.getByRole('button', { name: 'Add time off' }).click()
  await inDialog(page, 'Add').click()
  await expect(page.getByText('Choose a day.').first()).toBeVisible()
  await dialog(page).getByLabel('First day').fill(`2028-${month}-10`)
  await dialog(page).getByLabel('Last day').fill(`2028-${month}-12`)
  await expectGood(page)
  await inDialog(page, 'Add').click()
  const when = `10 ${name} 2028 – 12 ${name} 2028`
  const cancel = page.getByRole('button', { name: `Cancel ${when}` })
  await expect(cancel).toBeVisible()
  await expectGood(page)

  await cancel.click()
  await inDialog(page, 'Cancel time off').click()
  await expect(page.getByText('The time off was cancelled.')).toBeVisible()
  await expect(cancel).toHaveCount(0)
  await expectGood(page)
})
