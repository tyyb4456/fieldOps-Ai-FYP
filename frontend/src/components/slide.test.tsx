import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Slide } from './slide'

function show(isPending = false) {
  const onConfirm = vi.fn()
  render(
    <Slide pendingLabel="Sending…" isPending={isPending} onConfirm={onConfirm}>
      Start
    </Slide>,
  )
  const button = screen.getByRole('button')
  // jsdom measures nothing. The thumb has a width of 0 there, so its way is the whole button.
  Object.defineProperty(button, 'clientWidth', { value: 300 })
  return { button, onConfirm }
}

const finger = { pointerType: 'touch', isPrimary: true, pointerId: 1 }

function slide(button: HTMLElement, to: number) {
  fireEvent.pointerDown(button, { ...finger, clientX: 10 })
  fireEvent.pointerMove(button, { ...finger, clientX: 10 + to })
  fireEvent.pointerUp(button, { ...finger, clientX: 10 + to })
  // As a browser does.
  fireEvent.click(button, { detail: 1 })
}

function tap(button: HTMLElement) {
  fireEvent.pointerDown(button, { ...finger, clientX: 10 })
  fireEvent.pointerUp(button, { ...finger, clientX: 10 })
  fireEvent.click(button, { detail: 1 })
}

it('acts once at the end of the way, and not before', () => {
  const { button, onConfirm } = show()
  slide(button, 200)
  expect(onConfirm).not.toHaveBeenCalled()
  expect(button).toHaveTextContent('Start')

  slide(button, 290)
  expect(onConfirm).toHaveBeenCalledTimes(1)
})

it('asks again after a tap', () => {
  const { button, onConfirm } = show()
  tap(button)
  expect(onConfirm).not.toHaveBeenCalled()
  expect(button).toHaveTextContent('Tap again to do it')

  tap(button)
  expect(onConfirm).toHaveBeenCalledTimes(1)
})

it('does nothing when the page is scrolled instead', () => {
  const { button, onConfirm } = show()
  fireEvent.pointerDown(button, { ...finger, clientX: 10 })
  fireEvent.pointerMove(button, { ...finger, clientX: 290 })
  fireEvent.pointerCancel(button, finger)
  expect(onConfirm).not.toHaveBeenCalled()
})

it('is a button for the keyboard and the mouse', async () => {
  const { button, onConfirm } = show()
  await userEvent.tab()
  expect(button).toHaveFocus()
  await userEvent.keyboard('{Enter}')
  await userEvent.click(button)
  expect(onConfirm).toHaveBeenCalledTimes(2)
})

it('waits for the answer', async () => {
  const { button, onConfirm } = show(true)
  expect(button).toHaveTextContent('Sending…')
  await userEvent.click(button)
  slide(button, 290)
  expect(onConfirm).not.toHaveBeenCalled()
})
