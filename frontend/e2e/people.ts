import { expect, type Page } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'

/** Chooses one of the demo people on the local sign-in page. */
export async function signInAs(page: Page, name: string) {
  await page.goto('/')
  await page.getByRole('button', { name: new RegExp(`^${name}`) }).click()
}

/** No problems that a tool can find: labels, contrast, roles. Not a full check. */
export async function expectAccessible(page: Page) {
  // Something that is just fading has less contrast than it really has. Spinners never end.
  await page.evaluate(() =>
    Promise.allSettled(
      document
        .getAnimations()
        .filter((one) => one.effect?.getComputedTiming().endTime !== Infinity)
        .map((one) => one.finished),
    ),
  )
  const { violations } = await new AxeBuilder({ page }).analyze()
  expect(violations.map(({ id, nodes }) => `${id}: ${nodes[0]?.html}`)).toEqual([])
}

/** Nothing sticks out on the side. */
export async function expectNoSidewaysScroll(page: Page) {
  const extra = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )
  expect(extra).toBeLessThanOrEqual(0)
}
