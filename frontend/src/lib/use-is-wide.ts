import { useSyncExternalStore } from 'react'

// Tailwind's `lg`. Below, a table has no room beside the sidebar.
const WIDE = '(min-width: 64rem)'

function subscribe(notify: () => void) {
  const query = window.matchMedia(WIDE)
  query.addEventListener('change', notify)
  return () => query.removeEventListener('change', notify)
}

export const useIsWide = () =>
  useSyncExternalStore(subscribe, () => window.matchMedia(WIDE).matches)
