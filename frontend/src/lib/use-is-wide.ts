import { useSyncExternalStore } from 'react'

// Tailwind's `lg`. Below, a table has no room beside the sidebar.
const WIDE = '(min-width: 64rem)'

// A mouse or a trackpad, so most likely a keyboard too.
const POINTER = '(pointer: fine)'

const subscribeTo = (media: string) => (notify: () => void) => {
  const query = window.matchMedia(media)
  query.addEventListener('change', notify)
  return () => query.removeEventListener('change', notify)
}
const subscribeWide = subscribeTo(WIDE)
const subscribePointer = subscribeTo(POINTER)

export const useIsWide = () =>
  useSyncExternalStore(subscribeWide, () => window.matchMedia(WIDE).matches)

export const useHasKeyboard = () =>
  useSyncExternalStore(subscribePointer, () => window.matchMedia(POINTER).matches)
