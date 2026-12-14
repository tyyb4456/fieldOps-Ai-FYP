import { useState } from 'react'
import { FilterSelect } from '@/components/filter-select'
import { LoadMore } from '@/components/load-more'
import { Page } from '@/components/layout/page'
import { SearchField } from '@/components/search-field'
import { EmptyState, QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { AddAssetDialog } from '@/features/admin/setup/asset-dialogs'
import { AssetList } from '@/features/admin/setup/asset-list'
import { CatalogFilter } from '@/features/admin/setup/catalog-filter'
import { CustomerFilter } from '@/features/admin/setup/customer-choices'
import { setupPath } from '@/features/admin/setup/paths'
import { useAssets, useMayEdit } from '@/features/admin/setup/queries'
import { isShown } from '@/features/admin/setup/words'
import { useFilters } from '@/lib/use-filters'

const SHOWN = [
  ['', 'In use'],
  ['off', 'Retired'],
  ['all', 'All'],
] as const

export function Assets() {
  const [parameters, filter] = useFilters()
  const [isAdding, setAdding] = useState(false)
  const mayEdit = useMayEdit()
  const text = parameters.get('q') ?? ''
  const shown = parameters.get('show')
  const customer = parameters.get('customer') ?? ''
  const type = parameters.get('type') ?? ''
  const region = parameters.get('region') ?? ''
  const active = isShown(shown)
  const query = useAssets({
    q: text || undefined,
    status: active === undefined ? undefined : active ? 'active' : 'retired',
    customer_id: customer || undefined,
    asset_type_id: type || undefined,
    region_id: region || undefined,
  })
  const isFiltered = !!(text || shown || customer || type || region)

  return (
    <Page
      title="Equipment"
      back={{ to: setupPath.home, label: 'Setup' }}
      action={mayEdit && <Button onClick={() => setAdding(true)}>Add equipment</Button>}
    >
      <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-[2fr_2fr_1fr_1fr_1fr]">
        <div className="col-span-2 lg:col-span-1">
          <SearchField
            label="Search by number, product or place"
            value={text}
            onChange={(q) => filter({ q })}
          />
        </div>
        <div className="col-span-2 lg:col-span-1">
          <CustomerFilter value={customer} onChange={(id) => filter({ customer: id })} />
        </div>
        <CatalogFilter
          kind="asset-types"
          label="Type"
          value={type}
          onChange={(next) => filter({ type: next })}
        />
        <CatalogFilter
          kind="regions"
          label="Region"
          value={region}
          onChange={(next) => filter({ region: next })}
        />
        <div className="col-span-2 lg:col-span-1">
          <FilterSelect
            label="Show"
            value={shown ?? ''}
            options={SHOWN}
            onChange={(show) => filter({ show })}
          />
        </div>
      </div>
      <QueryState
        query={query}
        isEmpty={(assets) => assets.length === 0}
        empty={
          isFiltered ? (
            <EmptyState title="Nothing was found">Try other words or other filters.</EmptyState>
          ) : (
            <EmptyState title="There is no equipment yet">
              Add what your customers have, so that they can choose it when they report a problem.
            </EmptyState>
          )
        }
      >
        {(assets) => (
          <>
            <AssetList assets={assets} />
            <LoadMore query={query} />
          </>
        )}
      </QueryState>
      {isAdding && <AddAssetDialog onClose={() => setAdding(false)} />}
    </Page>
  )
}
