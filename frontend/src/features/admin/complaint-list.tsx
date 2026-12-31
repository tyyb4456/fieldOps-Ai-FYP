import { DateOnly } from '@/components/date-time'
import { RecordList, type Column } from '@/components/record-list'
import { StatusBadge } from '@/components/status-badge'
import type { ListedComplaint } from '@/features/complaints/queries'
import { Alerts, Severity } from '@/features/complaints/severity'
import { PRIORITIES } from '@/features/complaints/words'
import { EquipmentPicture } from '@/features/equipment/picture'
import { complaintPath } from './paths'
import { STATUS } from './words'

const COLUMNS: Column<ListedComplaint>[] = [
  { title: 'Status', cell: ({ status }) => <StatusBadge {...STATUS[status]} /> },
  {
    title: 'Problem',
    cell: ({ description }) => <p className="line-clamp-2">{description}</p>,
    className: '2xl:min-w-48',
  },
  {
    title: 'Customer',
    cell: ({ account_name, asset_type }) => (
      <>
        {account_name}
        {asset_type && <span className="block text-muted-foreground">{asset_type}</span>}
      </>
    ),
    className: 'min-w-44',
  },
  {
    title: 'How bad',
    cell: ({ severity }) => <Severity severity={severity} />,
    className: 'min-w-32',
  },
  {
    title: 'Priority',
    cell: ({ priority }) => priority && <StatusBadge {...PRIORITIES[priority]} />,
  },
  {
    title: 'Reported',
    cell: ({ created_at }) => <DateOnly at={created_at} />,
    className: 'whitespace-nowrap',
  },
]

export function ComplaintList({ complaints }: { complaints: ListedComplaint[] }) {
  return (
    <RecordList
      label="Complaints"
      items={complaints}
      keyOf={({ complaint_id }) => complaint_id}
      link={({ complaint_id, display_reference }) => ({
        to: complaintPath(complaint_id),
        text: display_reference,
      })}
      linkTitle="Number"
      columns={COLUMNS}
      picture={({ asset_type }) => <EquipmentPicture type={asset_type} />}
      card={({ status, description, severity, priority, account_name, created_at }) => (
        <>
          <p className="mt-1 line-clamp-2 wrap-anywhere">{description}</p>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
            <StatusBadge {...STATUS[status]} />
            <Alerts severity={severity} priority={priority} />
            <span className="wrap-anywhere">
              {account_name} · <DateOnly at={created_at} />
            </span>
          </div>
        </>
      )}
    />
  )
}
