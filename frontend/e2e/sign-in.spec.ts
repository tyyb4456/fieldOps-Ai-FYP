import { expect, test } from '@playwright/test'
import { expectAccessible, expectNoSidewaysScroll, signInAs } from './people'

const AREAS = [
  ['Farah Malik', 'Customer', '/customer', 'Home'],
  ['Demo Admin', 'Admin', '/admin', 'Overview'],
  ['Amir Raza', 'Technician', '/technician', 'My jobs'],
] as const

for (const [name, role, path, title] of AREAS) {
  test(`${name} lands in the area for the role ${role}`, async ({ page }) => {
    await signInAs(page, name)

    await expect(page.getByRole('heading', { level: 1, name: title })).toBeVisible()
    await expect(page).toHaveURL(path)
    await expectAccessible(page)
    await expectNoSidewaysScroll(page)

    await page.getByRole('link', { name: 'Profile', exact: true }).click()
    await expect(page.getByRole('definition').getByText(role, { exact: true })).toBeVisible()
    await expectAccessible(page)
    await expectNoSidewaysScroll(page)
  })
}

test('a customer gets no page of the admins', async ({ page }) => {
  await signInAs(page, 'Farah Malik')
  await expect(page.getByRole('heading', { name: 'Home' })).toBeVisible()

  await page.goto('/admin/reviews')

  await expect(page.getByRole('heading', { name: 'This page is not for you' })).toBeVisible()
  await expectAccessible(page)
})

test('a person with several roles and organizations chooses and switches', async ({ page }) => {
  await signInAs(page, 'Maya Lind')
  await expect(page.getByRole('heading', { name: 'Choose an organization' })).toBeVisible()
  await expectAccessible(page)
  await page.getByRole('button', { name: /^FieldOps AI Demo(?! Two)/ }).click()

  const roles = page.getByRole('navigation', { name: 'Switch role' })
  await expect(page).toHaveURL('/admin')
  await roles.getByRole('link', { name: 'Customer' }).click()
  await expect(page).toHaveURL('/customer')
  await expect(page.getByRole('heading', { level: 1, name: 'Home' })).toBeVisible()
  await expectAccessible(page)
  await expectNoSidewaysScroll(page)

  await page.reload()
  await expect(page.getByRole('heading', { level: 1, name: 'Home' })).toBeVisible()

  await page.getByRole('link', { name: 'Profile', exact: true }).click()
  await page.getByRole('button', { name: /FieldOps AI Demo Two/ }).click()
  await expect(page).toHaveURL('/admin')
  await expect(roles).toBeHidden()
})

test('a person without a role is told so', async ({ page }) => {
  await signInAs(page, 'Noah Berg')

  await expect(
    page.getByRole('heading', { name: 'You have no access to an organization' }),
  ).toBeVisible()
})

test('the keyboard reaches the content without the navigation', async ({ page, isMobile }) => {
  test.skip(isMobile, 'There is no keyboard on a phone.')
  await signInAs(page, 'Demo Admin')
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible()
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible()

  await page.keyboard.press('Tab')
  await expect(page.getByRole('link', { name: 'Skip to content' })).toBeFocused()
  await page.keyboard.press('Enter')

  await expect(page.getByRole('main')).toBeFocused()
})

test('after signing out, nothing of the person is left', async ({ page }) => {
  await signInAs(page, 'Farah Malik')
  await page.getByRole('link', { name: 'Profile', exact: true }).click()
  await page.getByRole('main').getByRole('button', { name: 'Sign out' }).click()
  await expect(page.getByRole('heading', { name: 'Local sign-in' })).toBeVisible()

  await page.goBack()

  await expect(page.getByRole('heading', { name: 'Local sign-in' })).toBeVisible()
  await expect(page.getByText('demo.farah@example.com')).toBeHidden()
  expect(await page.evaluate(() => sessionStorage.length)).toBe(0)
})
