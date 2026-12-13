import { expect, test } from '@playwright/test'
import { expectAccessible, expectNoSidewaysScroll, signInAs } from './people'

test.describe('signing in', () => {
  for (const [name, role] of [
    ['Farah Malik', 'Customer'],
    ['Demo Admin', 'Admin'],
    ['Amir Raza', 'Technician'],
  ] as const) {
    test(`${name} is recognized as ${role}`, async ({ page }) => {
      await signInAs(page, name)

      await expect(page.getByRole('heading', { name })).toBeVisible()
      await expect(page.getByText(role, { exact: true })).toBeVisible()
      await expectAccessible(page)
      await expectNoSidewaysScroll(page)
    })
  }

  test('after signing out, nothing of the person is left', async ({ page }) => {
    await signInAs(page, 'Farah Malik')
    await expect(page.getByRole('heading', { name: 'Farah Malik' })).toBeVisible()

    await page.getByRole('button', { name: 'Sign out' }).click()

    await expect(page.getByRole('heading', { name: 'Local sign-in' })).toBeVisible()
    await page.goto('/')
    await expect(page.getByRole('heading', { name: 'Local sign-in' })).toBeVisible()
  })
})
