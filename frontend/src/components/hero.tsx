import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

interface HeroProps {
  /** A drawing, beside the words where there is room. On a phone it is small. */
  picture: ReactNode
  children: ReactNode
  className?: string
}

/** The most important thing of a page, in the strong color of the role. At most one on a page. */
export function Hero({ picture, children, className }: HeroProps) {
  return (
    <div
      className={cn(
        // The ring of what has the focus must be seen on the dark ground too.
        'relative grid items-center gap-5 rounded-3xl bg-strong p-5 text-strong-foreground [--ring:var(--strong-foreground)] sm:grid-cols-[minmax(0,1fr)_11rem] sm:p-6',
        className,
      )}
    >
      <div className="max-sm:w-28 sm:order-last">{picture}</div>
      <div className="flex min-w-0 flex-col items-start gap-3">{children}</div>
    </div>
  )
}
