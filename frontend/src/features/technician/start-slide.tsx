import { toast } from 'sonner'
import { Slide } from '@/components/slide'
import { messageOf, type ApiError } from '@/lib/api/errors'
import type { Job } from './queries'
import { useStart } from './queries'

/** The person reads what it changes before they slide it. */
export function StartSlide({ job }: { job: Pick<Job, 'work_order_id' | 'version'> }) {
  const start = useStart(job.work_order_id)
  // Not the callbacks of `mutate`: they are lost when this is gone, and the new list comes first.
  const send = () =>
    void start.mutateAsync({ expected_version: job.version }).then(
      () => {
        toast.success('The work has started.')
        document.getElementById('content')?.focus()
      },
      // As a toast: after a conflict this button may be gone.
      (error: ApiError) => void toast.error(messageOf(error)),
    )
  return (
    <>
      <p>Start it when you are there. From then on, the customer has to ask us to cancel it.</p>
      <Slide pendingLabel="Sending…" isPending={start.isPending} onConfirm={send}>
        Start the work
      </Slide>
    </>
  )
}
