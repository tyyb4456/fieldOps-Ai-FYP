import { toast } from 'sonner'
import { TextDialog } from '@/components/forms/text-dialog'
import type { WorkOrder } from '@/features/work-orders/queries'
import { useAddUpdate } from './queries'

const MAX_DESCRIPTION = 4000

interface PartDialogProps {
  job: Pick<WorkOrder, 'work_order_id' | 'display_reference'>
  allowed: boolean
  onClose: () => void
}

/** In the technician's words. There is no list of parts to choose from. */
export function PartDialog({ job, allowed, onClose }: PartDialogProps) {
  return (
    <TextDialog
      words={{
        title: `Add a part to ${job.display_reference}`,
        description: 'Our team can read it, and it will be in your report.',
        label: 'Which part did you use?',
        hint: 'With its size or number, for example: Seal 12 mm. One part per line.',
        missing: 'Write which part you used.',
        submitLabel: 'Save part',
      }}
      max={MAX_DESCRIPTION}
      allowed={allowed}
      action={useAddUpdate(job.work_order_id)}
      input={(description) => ({ observation_type: 'part_used' as const, description })}
      onDone={() => void toast.success('The part was saved.')}
      onClose={onClose}
    />
  )
}
