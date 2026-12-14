import { useState } from 'react'
import { FilterSelect } from '@/components/filter-select'
import { LoadMore } from '@/components/load-more'
import { Page } from '@/components/layout/page'
import { SearchField } from '@/components/search-field'
import { EmptyState, QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { AddEntryDialog } from '@/features/admin/setup/catalog-dialogs'
import { CatalogList } from '@/features/admin/setup/catalog-list'
import { CATALOGS } from '@/features/admin/setup/catalog-words'
import { setupPath } from '@/features/admin/setup/paths'
import { useCatalog, useMayEdit, type CatalogKind } from '@/features/admin/setup/queries'
import { isShown, SHOWN } from '@/features/admin/setup/words'
import { useFilters } from '@/lib/use-filters'

/** Skills, regions, or types of equipment. */
export function Catalog({ kind }: { kind: CatalogKind }) {
  const { title, one, about, empty } = CATALOGS[kind]
  const [parameters, filter] = useFilters()
  const [isAdding, setAdding] = useState(false)
  const mayEdit = useMayEdit()
  const text = parameters.get('q') ?? ''
  const shown = parameters.get('show')
  const query = useCatalog(kind, { q: text || undefined, active: isShown(shown) })
  const add = mayEdit && <Button onClick={() => setAdding(true)}>Add {one}</Button>
  const isFiltered = !!(text || shown)

  return (
    <Page title={title} back={{ to: setupPath.home, label: 'Setup' }} action={add}>
      <p className="mb-6 max-w-prose text-muted-foreground">{about}</p>
      <div className="mb-6 grid gap-4 sm:grid-cols-[2fr_1fr]">
        <SearchField label="Search by name or code" value={text} onChange={(q) => filter({ q })} />
        <FilterSelect
          label="Show"
          value={shown ?? ''}
          options={SHOWN}
          onChange={(show) => filter({ show })}
        />
      </div>
      <QueryState
        query={query}
        isEmpty={(entries) => entries.length === 0}
        empty={
          isFiltered ? (
            <EmptyState title="Nothing was found">Try other words or other filters.</EmptyState>
          ) : (
            <EmptyState title="There is nothing here yet">{empty}</EmptyState>
          )
        }
      >
        {(entries) => (
          <>
            <CatalogList kind={kind} label={title} entries={entries} />
            <LoadMore query={query} />
          </>
        )}
      </QueryState>
      {isAdding && <AddEntryDialog kind={kind} onClose={() => setAdding(false)} />}
    </Page>
  )
}
