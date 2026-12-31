import { Link } from 'react-router'
import { DateTime } from '@/components/date-time'
import { Hero } from '@/components/hero'
import { StatusBadge } from '@/components/status-badge'
import { ProgressPipe } from '@/features/complaints/progress-pipe'
import { Alerts } from '@/features/complaints/severity'
import { EquipmentPicture } from '@/features/equipment/picture'
import { nextJob } from './next-job'
import { jobPath } from './paths'
import type { Job } from './queries'
import { StartSlide } from './start-slide'
import { JOB_STATUS } from './words'

/** Where to go, and what is broken there. The whole card is the link. The next job is big. */
export function JobCards({ jobs }: { jobs: Job[] }) {
  const next = nextJob(jobs)
  const others = jobs.filter((job) => job !== next)
  return (
    <ul aria-label="Jobs" className="flex flex-col gap-3">
      {next && (
        <li>
          <NextJob job={next} />
        </li>
      )}
      {others.map((job) => (
        <li
          key={job.work_order_id}
          className="relative grid grid-cols-[4.5rem_minmax(0,1fr)] items-start gap-x-4 rounded-2xl border bg-card p-3 pr-4 transition-colors hover:border-primary/50 has-focus-visible:ring-3 has-focus-visible:ring-ring/50"
        >
          <EquipmentPicture type={job.complaint.asset?.type_name} />
          <div className="flex min-w-0 flex-col items-start gap-2">
            <p className="line-clamp-2 font-heading text-lg leading-snug font-medium wrap-anywhere">
              {job.complaint.description}
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge {...JOB_STATUS[job.status]} />
              <JobAlerts job={job} />
            </div>
            <JobPlace job={job} className="text-sm text-muted-foreground" />
            <p className="text-sm text-muted-foreground">
              <JobLink job={job} />
            </p>
          </div>
        </li>
      ))}
    </ul>
  )
}

function NextJob({ job }: { job: Job }) {
  const { complaint, status, allowed_actions } = job
  return (
    <Hero
      picture={<EquipmentPicture type={complaint.asset?.type_name} />}
      className="has-[a:focus-visible]:ring-3 has-[a:focus-visible]:ring-primary"
    >
      <p className="line-clamp-3 font-heading text-2xl leading-tight font-semibold wrap-anywhere">
        {complaint.description}
      </p>
      <JobPlace job={job} />
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge {...JOB_STATUS[status]} />
        <JobAlerts job={job} />
      </div>
      <ProgressPipe
        status={complaint.status}
        isDecoration
        className="h-4 w-full bg-strong-foreground/15 inset-ring-strong-foreground/40"
      />
      <p className="text-sm text-strong-foreground/85">
        <JobLink job={job} />
      </p>
      {allowed_actions.includes('start') && (
        // Above the link that covers the card.
        <div className="relative z-10 flex w-full flex-col gap-3">
          <StartSlide job={job} />
        </div>
      )}
    </Hero>
  )
}

const JobLink = ({ job: { work_order_id, display_reference, complaint } }: { job: Job }) => (
  <Link to={jobPath(work_order_id)} className="outline-none after:absolute after:inset-0">
    {display_reference}
    {complaint.asset && ` · ${complaint.asset.type_name}`}
  </Link>
)

/** Only what is not as usual. A light ground, because the reds are made for one. */
const JobAlerts = ({ job: { blocker, complaint } }: { job: Job }) => (
  <>
    {blocker && <StatusBadge label="Cannot go on" tone="attention" />}
    <Alerts severity={complaint.severity} priority={complaint.priority} />
  </>
)

function JobPlace({ job, className }: { job: Job; className?: string }) {
  const { asset, account_name } = job.complaint
  const place = [account_name, asset?.site_address, asset?.location]
  return (
    <div className={className}>
      <p className="wrap-anywhere">{place.filter(Boolean).join(' · ')}</p>
      {job.scheduled_start && (
        <p>
          <DateTime at={job.scheduled_start} />
        </p>
      )}
    </div>
  )
}
