import type { Schemas } from '@/lib/api/client'
import { cn } from '@/lib/utils'
import { PROGRESS, STEPS } from './progress'

interface ProgressPipeProps {
  status: Schemas['ComplaintStatus']
  className?: string
}

/** How far a repair is: a glass pipe that fills. The status stands beside it in words. */
export function ProgressPipe({ status, className }: ProgressPipeProps) {
  const progress = PROGRESS[status]
  if (!progress) return null
  const { step, filled } = progress
  return (
    <div
      role="img"
      aria-label={`Step ${step} of ${STEPS.length}: ${STEPS[step - 1]}`}
      className={cn(
        'relative h-3 overflow-hidden rounded-full bg-foreground/8 p-0.5 inset-ring-2 inset-ring-foreground/20',
        className,
      )}
    >
      <div
        data-filled={filled}
        style={{ width: `${filled}%` }}
        className="h-full rounded-full bg-linear-to-b from-liquid-light via-liquid to-liquid-deep transition-[width] duration-700 ease-out motion-reduce:transition-none"
      />
    </div>
  )
}
