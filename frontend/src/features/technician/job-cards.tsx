import { Link } from 'react-router'
import { DateTime } from '@/components/date-time'
import { StatusBadge } from '@/components/status-badge'
import { Alerts } from '@/features/complaints/severity'
import { jobPath } from './paths'
import type { Job } from './queries'
import { JOB_STATUS } from './words'

/** Where to go, and what is broken there. The whole card is the link. */
export function JobCards({ jobs }: { jobs: Job[] }) {
  return (
    <ul aria-label="Jobs" className="flex flex-col gap-3">
      {jobs.map(({ work_order_id, display_reference, status, complaint, ...job }) => {
        const { scheduled_start, blocker } = job
        const { asset, account_name, description } = complaint
        const place = [account_name, asset?.site_address, asset?.location]
        return (
          <li
            key={work_order_id}
            className="relative rounded-lg border bg-card p-4 hover:border-primary/50 has-focus-visible:ring-3 has-focus-visible:ring-ring/50"
          >
            <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
              <Link
                to={jobPath(work_order_id)}
                className="font-medium outline-none after:absolute after:inset-0"
              >
                {display_reference}
                {asset && ` · ${asset.type_name}`}
              </Link>
              <StatusBadge {...JOB_STATUS[status]} />
            </div>
            <p className="mt-1 line-clamp-2 wrap-anywhere">{description}</p>
            <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
              {blocker && <StatusBadge label="Cannot go on" tone="attention" />}
              <Alerts severity={complaint.severity} priority={complaint.priority} />
              <span className="wrap-anywhere">{place.filter(Boolean).join(' · ')}</span>
              {scheduled_start && <DateTime at={scheduled_start} />}
            </div>
          </li>
        )
      })}
    </ul>
  )
}
