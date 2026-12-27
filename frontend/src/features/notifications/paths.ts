import { complaintPath as adminComplaintPath, reviewPath } from '@/features/admin/paths'
import { complaintPath as ownComplaintPath } from '@/features/customer/paths'
import type { Role } from '@/features/identity/use-me'
import { jobPath } from '@/features/technician/paths'
import type { Notification } from './queries'

export const notificationsPath = (area: Role) => `/${area}/notifications`

/** What a click opens. Null: the job is not theirs any more, so there is nothing to open. */
export function targetOf(notification: Notification): string | null {
  const { area, complaint_id, work_order_id, review_id } = notification
  if (area === 'technician') return work_order_id && jobPath(work_order_id)
  if (area === 'customer') return complaint_id && ownComplaintPath(complaint_id)
  if (review_id) return reviewPath(review_id)
  return complaint_id && adminComplaintPath(complaint_id)
}
