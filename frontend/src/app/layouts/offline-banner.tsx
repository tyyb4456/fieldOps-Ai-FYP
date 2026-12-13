import { useSyncExternalStore } from 'react'

function subscribe(listener: () => void) {
  window.addEventListener('online', listener)
  window.addEventListener('offline', listener)
  return () => {
    window.removeEventListener('online', listener)
    window.removeEventListener('offline', listener)
  }
}

export function OfflineBanner() {
  const online = useSyncExternalStore(subscribe, () => navigator.onLine)
  return (
    // Always there, so that a screen reader notices when the text appears.
    <div role="status">
      {!online && (
        <p className="bg-attention px-4 py-2 text-sm text-attention-foreground">
          You are offline. You may see old data, and changes cannot be saved.
        </p>
      )}
    </div>
  )
}
