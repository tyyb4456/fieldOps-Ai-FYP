import { Link } from 'react-router'
import { DateOnly } from '@/components/date-time'
import { StatusBadge } from '@/components/status-badge'
import type { ListedComplaint } from '@/features/complaints/queries'
import { complaintPath } from './paths'
import { STATUS } from './words'

/** Cards in a list. The whole card is the link. */
export function ComplaintCards({ complaints }: { complaints: ListedComplaint[] }) {
  return (
    <ul className="flex flex-col gap-3">
      {complaints.map((complaint) => (
        <li
          key={complaint.complaint_id}
          className="relative rounded-lg border bg-card p-4 hover:border-primary/50 has-focus-visible:ring-3 has-focus-visible:ring-ring/50"
        >
          <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
            <Link
              to={complaintPath(complaint.complaint_id)}
              className="font-medium outline-none after:absolute after:inset-0"
            >
              {complaint.display_reference}
            </Link>
            <StatusBadge {...STATUS[complaint.status]} />
          </div>
          {complaint.content_deleted_at ? (
            <p className="mt-1 text-muted-foreground">The details were deleted.</p>
          ) : (
            <p className="mt-1 line-clamp-2 wrap-anywhere">{complaint.description}</p>
          )}
          <p className="mt-2 text-sm wrap-anywhere text-muted-foreground">
            {complaint.asset_type && `${complaint.asset_type} · `}
            <DateOnly at={complaint.created_at} />
          </p>
        </li>
      ))}
    </ul>
  )
}
