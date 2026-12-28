import { expect, test } from '@playwright/test'
import { signInAs } from './people'

/** The backend of these tests has no limits worth the name, so its refusal is made up here. */
test('says when to try again after too many requests', async ({ page }) => {
  await signInAs(page, 'Farah Malik')
  await expect(page.getByRole('heading', { level: 1, name: 'Home' })).toBeVisible()

  const list = '**/api/v1/complaints?*'
  let asked = 0
  await page.route(list, (route) => {
    asked += 1
    return route.fulfill({
      status: 429,
      headers: { 'Retry-After': '40' },
      json: {
        error: {
          code: 'RATE_LIMITED',
          message: 'Too many requests in a short time. Try again in 40 seconds.',
          details: { remaining: 0, retry_after_seconds: 40 },
          request_id: 'e2e',
        },
      },
    })
  })
  await page.goto('/customer/complaints')
  await expect(page.getByText(/Try again in 40 seconds/).first()).toBeVisible()
  // Each list has asked once, and not again and again.
  const before = asked
  await page.waitForTimeout(3_000)
  expect(asked).toBe(before)

  await page.unroute(list)
  await page.getByRole('button', { name: 'Try again' }).first().click()
  await expect(page.getByText(/Try again in 40 seconds/)).toHaveCount(0)
})
