import type { ReactNode } from 'react'
import { EquipmentPicture } from '@/features/equipment/picture'
import type { Schemas } from '@/lib/api/client'
import { PROGRESS, stepText } from './progress'
import { ProgressPipe } from './progress-pipe'

interface JourneyProps {
  complaint: Pick<Schemas['ComplaintInfo'], 'status' | 'asset'>
  children?: ReactNode
}

/** At the top of a complaint or job: what it is about, and how far the repair is. */
export function Journey({ complaint: { status, asset }, children }: JourneyProps) {
  const progress = PROGRESS[status]
  return (
    <div className="flex flex-col gap-4 rounded-3xl border bg-card p-4 sm:p-5">
      <div className="flex items-center gap-4">
        <EquipmentPicture type={asset?.type_name} className="w-24 shrink-0 sm:w-32" />
        <div className="flex min-w-0 flex-1 flex-col items-start gap-2">
          {children}
          {progress && <p className="text-sm text-muted-foreground">{stepText(progress)}</p>}
        </div>
      </div>
      <ProgressPipe status={status} isDecoration className="h-5" />
    </div>
  )
}
