import { useEffect, type CSSProperties } from 'react'
import { toast, Toaster as Sonner } from 'sonner'

/**
 * Shows what `toast()` says. Belongs to one person: what is still shown disappears with them.
 * At the top, because a phone has the navigation at the bottom.
 */
export function Toaster() {
  useEffect(() => () => void toast.dismiss(), [])
  return (
    <Sonner
      position="top-center"
      style={
        {
          fontFamily: 'inherit',
          '--normal-bg': 'var(--popover)',
          '--normal-text': 'var(--popover-foreground)',
          '--normal-border': 'var(--border)',
          '--border-radius': 'var(--radius)',
        } as CSSProperties
      }
      toastOptions={{ duration: 6000, style: { fontSize: '0.875rem' } }}
    />
  )
}
