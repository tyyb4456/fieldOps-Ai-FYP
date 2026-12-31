import { useId, type ReactNode } from 'react'
import type { LucideIcon } from 'lucide-react'
import { DateTime } from '@/components/date-time'
import { cn } from '@/lib/utils'

interface FrameProps {
  title: string
  at: string
  icon: LucideIcon
  waits?: boolean
  children?: ReactNode
}

export function Frame({ title, at, icon: Icon, waits = false, children }: FrameProps) {
  const id = useId()
  return (
    <div
      role="group"
      aria-labelledby={id}
      className={cn(
        'flex w-full flex-col items-start gap-2 rounded-2xl px-4 py-3',
        // Amber is only for what waits for this person (Doc 10 §15).
        waits ? 'bg-attention text-attention-foreground' : 'border bg-card',
      )}
    >
      <p id={id} className="flex items-start gap-2 font-medium">
        <Icon aria-hidden className="mt-1 size-4 shrink-0" />
        {title}
      </p>
      {children}
      <p className={cn('text-xs', !waits && 'text-muted-foreground')}>
        <DateTime at={at} />
      </p>
    </div>
  )
}
