import type { Schemas } from '@/lib/api/client'
import { cn } from '@/lib/utils'
import { PROGRESS, stepText } from './progress'

interface ProgressPipeProps {
  status: Schemas['ComplaintStatus']
  /** The step stands beside it in words, or it is inside of a link with a name. */
  isDecoration?: boolean
  className?: string
}

/** How far a repair is: a glass pipe that fills. The status stands beside it in words. */
export function ProgressPipe({ status, isDecoration = false, className }: ProgressPipeProps) {
  const progress = PROGRESS[status]
  if (!progress) return null
  return (
    <div
      {...(isDecoration
        ? { 'aria-hidden': true }
        : { role: 'img', 'aria-label': stepText(progress) })}
      className={cn(
        'relative h-3 overflow-hidden rounded-full bg-foreground/8 p-0.5 inset-ring-2 inset-ring-foreground/20',
        className,
      )}
    >
      <div
        style={{ width: `${progress.filled}%` }}
        className="h-full rounded-full bg-linear-to-b from-liquid-light via-liquid to-liquid-deep transition-[width] duration-700 ease-out motion-reduce:transition-none"
      />
    </div>
  )
}
