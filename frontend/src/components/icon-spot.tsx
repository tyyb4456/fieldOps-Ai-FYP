import type { LucideIcon } from 'lucide-react'
import { cn } from '@/lib/utils'

/** An icon on the color of the role. Only a decoration. */
export function IconSpot({ icon: Icon, className }: { icon: LucideIcon; className?: string }) {
  return (
    <span
      aria-hidden
      className={cn(
        'flex size-12 shrink-0 items-center justify-center rounded-full bg-area text-area-foreground',
        className,
      )}
    >
      <Icon className="size-1/2" />
    </span>
  )
}
