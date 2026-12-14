import { RecordList, type Column } from '@/components/record-list'
import { StatusBadge } from '@/components/status-badge'
import { Badge } from '@/components/ui/badge'
import { setupPath } from './paths'
import type { ListedTechnician } from './queries'
import { INVITATIONS, inUse, WARNINGS } from './words'

/** What is missing. They can be saved like this, so nothing here is an error. */
function Warnings({ technician: { status, warnings } }: { technician: ListedTechnician }) {
  return (
    <>
      {status === 'inactive' && <StatusBadge {...inUse(false)} />}
      {warnings.map((warning) => (
        <Badge key={warning} variant="outline" className="shrink whitespace-normal">
          {WARNINGS[warning]}
        </Badge>
      ))}
    </>
  )
}

const limit = ({ max_active_jobs }: ListedTechnician) => max_active_jobs ?? 'No own limit'

const COLUMNS: Column<ListedTechnician>[] = [
  { title: 'Reference', cell: ({ employee_ref }) => employee_ref },
  {
    title: 'To do',
    cell: (technician) => (
      <div className="flex flex-wrap gap-1">
        <Warnings technician={technician} />
      </div>
    ),
  },
  { title: 'Skills', cell: ({ skill_count }) => skill_count },
  { title: 'Regions', cell: ({ region_count }) => region_count },
  { title: 'Job limit', cell: limit, className: 'whitespace-nowrap' },
  { title: 'Sign-in', cell: ({ invitation_status }) => INVITATIONS[invitation_status] },
]

export function TechnicianList({ technicians }: { technicians: ListedTechnician[] }) {
  return (
    <RecordList
      label="Technicians"
      items={technicians}
      keyOf={({ id }) => id}
      link={({ id, name }) => ({ to: setupPath.technician(id), text: name })}
      linkTitle="Name"
      columns={COLUMNS}
      card={(technician) => (
        <>
          <p className="text-sm wrap-anywhere text-muted-foreground">
            {[technician.employee_ref, INVITATIONS[technician.invitation_status]]
              .filter(Boolean)
              .join(' · ')}
          </p>
          <div className="mt-2 flex flex-wrap gap-1 empty:hidden">
            <Warnings technician={technician} />
          </div>
        </>
      )}
    />
  )
}
