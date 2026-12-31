import { Link } from 'react-router'
import { DateOnly } from '@/components/date-time'
import { StatusBadge } from '@/components/status-badge'
import { ProgressPipe } from '@/features/complaints/progress-pipe'
import type { ListedComplaint } from '@/features/complaints/queries'
import { EquipmentPicture } from '@/features/equipment/picture'
import { complaintPath } from './paths'
import { STATUS } from './words'

/**
 * The equipment and the person's own words come first. The whole card is the link, and its name is
 * the number, which is the same everywhere.
 */
export function ComplaintCards({ complaints }: { complaints: ListedComplaint[] }) {
  return (
    <ul className="flex flex-col gap-3">
      {complaints.map((complaint) => (
        <li
          key={complaint.complaint_id}
          className="relative grid grid-cols-[4.5rem_minmax(0,1fr)] items-start gap-x-4 rounded-2xl border bg-card p-3 pr-4 transition-colors hover:border-primary/50 has-focus-visible:ring-3 has-focus-visible:ring-ring/50"
        >
          <EquipmentPicture type={complaint.asset_type} />
          <div className="flex min-w-0 flex-col items-start gap-2">
            {complaint.content_deleted_at ? (
              <p className="text-muted-foreground">The details were deleted.</p>
            ) : (
              <p className="line-clamp-2 font-heading text-lg leading-snug font-medium wrap-anywhere">
                {complaint.description}
              </p>
            )}
            <StatusBadge {...STATUS[complaint.status]} />
            <ProgressPipe status={complaint.status} isDecoration className="w-full" />
            <p className="text-sm wrap-anywhere text-muted-foreground">
              <Link
                to={complaintPath(complaint.complaint_id)}
                className="outline-none after:absolute after:inset-0"
              >
                {complaint.display_reference}
              </Link>
              {complaint.asset_type && ` · ${complaint.asset_type}`} ·{' '}
              <DateOnly at={complaint.created_at} />
            </p>
          </div>
        </li>
      ))}
    </ul>
  )
}
