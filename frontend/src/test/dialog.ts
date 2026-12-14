import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

/** Short words for tests of a page with dialogs. */

export const press = (name: string | RegExp) =>
  userEvent.click(screen.getByRole('button', { name }))
export const dialog = () => within(screen.getByRole('dialog'))
export const send = (name: string) => userEvent.click(dialog().getByRole('button', { name }))
export const field = (label: string | RegExp) => dialog().getByLabelText(label)
/** Puts this text there, in place of what was there. */
export async function fill(label: string | RegExp, text: string) {
  await userEvent.clear(field(label))
  if (text) await userEvent.type(field(label), text)
}
export const choose = (label: string | RegExp, option: string) =>
  userEvent.selectOptions(field(label), option)
export const isClosed = () =>
  waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
