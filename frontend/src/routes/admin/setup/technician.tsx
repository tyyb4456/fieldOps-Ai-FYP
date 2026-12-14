import { useParams } from 'react-router'
import { Page } from '@/components/layout/page'
import { QueryState } from '@/components/states'
import { setupPath } from '@/features/admin/setup/paths'
import { useTechnician } from '@/features/admin/setup/queries'
import { TechnicianDetail } from '@/features/admin/setup/technician-detail'

export function Technician() {
  const { technicianId = '' } = useParams()
  const query = useTechnician(technicianId)
  return (
    <Page
      title={query.data?.name ?? 'Technician'}
      back={{ to: setupPath.technicians, label: 'Technicians' }}
    >
      <QueryState query={query}>
        {(technician) => <TechnicianDetail key={technician.id} technician={technician} />}
      </QueryState>
    </Page>
  )
}
