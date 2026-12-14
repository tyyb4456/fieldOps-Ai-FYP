import { useState } from 'react'
import { FilterSelect } from '@/components/filter-select'
import { LoadMore } from '@/components/load-more'
import { Page } from '@/components/layout/page'
import { SearchField } from '@/components/search-field'
import { EmptyState, QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { CatalogFilter } from '@/features/admin/setup/catalog-filter'
import { setupPath } from '@/features/admin/setup/paths'
import { useMayEdit, useTechnicians } from '@/features/admin/setup/queries'
import { AddTechnicianDialog } from '@/features/admin/setup/technician-dialogs'
import { TechnicianList } from '@/features/admin/setup/technician-list'
import { ALL, INVITATIONS, isShown, SHOWN, WARNINGS } from '@/features/admin/setup/words'
import type { Schemas } from '@/lib/api/client'
import { oneOf, useFilters } from '@/lib/use-filters'

const WARNING_NAMES = Object.keys(WARNINGS) as Schemas['SetupWarning'][]
const STATES = Object.keys(INVITATIONS) as Schemas['InvitationState'][]

export function Technicians() {
  const [parameters, filter] = useFilters()
  const [isAdding, setAdding] = useState(false)
  const mayEdit = useMayEdit()
  const text = parameters.get('q') ?? ''
  const shown = parameters.get('show')
  const warning = oneOf(parameters.get('warning'), WARNING_NAMES)
  const invitation = oneOf(parameters.get('invitation'), STATES)
  const skill = parameters.get('skill') ?? ''
  const region = parameters.get('region') ?? ''
  const active = isShown(shown)
  const query = useTechnicians({
    q: text || undefined,
    status: active === undefined ? undefined : active ? 'active' : 'inactive',
    warning,
    invitation_status: invitation,
    skill: skill || undefined,
    region: region || undefined,
  })
  const isFiltered = !!(text || shown || warning || invitation || skill || region)

  return (
    <Page
      title="Technicians"
      back={{ to: setupPath.home, label: 'Setup' }}
      action={mayEdit && <Button onClick={() => setAdding(true)}>Add technician</Button>}
    >
      <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-3">
        <div className="col-span-2 lg:col-span-1">
          <SearchField
            label="Search by name, email or reference"
            value={text}
            onChange={(q) => filter({ q })}
          />
        </div>
        <FilterSelect
          label="Show"
          value={shown ?? ''}
          options={SHOWN}
          onChange={(show) => filter({ show })}
        />
        <FilterSelect
          label="Missing"
          value={warning ?? ''}
          options={[ALL, ...WARNING_NAMES.map((one) => [one, WARNINGS[one]] as const)]}
          onChange={(next) => filter({ warning: next })}
        />
        <FilterSelect
          label="Sign-in"
          value={invitation ?? ''}
          options={[ALL, ...STATES.map((one) => [one, INVITATIONS[one]] as const)]}
          onChange={(next) => filter({ invitation: next })}
        />
        <CatalogFilter
          kind="skills"
          label="Skill"
          value={skill}
          onChange={(next) => filter({ skill: next })}
        />
        <CatalogFilter
          kind="regions"
          label="Region"
          value={region}
          onChange={(next) => filter({ region: next })}
        />
      </div>
      <QueryState
        query={query}
        isEmpty={(technicians) => technicians.length === 0}
        empty={
          isFiltered ? (
            <EmptyState title="Nothing was found">Try other words or other filters.</EmptyState>
          ) : (
            <EmptyState title="There are no technicians yet">
              Add the people who go to your customers.
            </EmptyState>
          )
        }
      >
        {(technicians) => (
          <>
            <TechnicianList technicians={technicians} />
            <LoadMore query={query} />
          </>
        )}
      </QueryState>
      {isAdding && <AddTechnicianDialog onClose={() => setAdding(false)} />}
    </Page>
  )
}
