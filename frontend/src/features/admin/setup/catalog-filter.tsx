import { FilterSelect } from '@/components/filter-select'
import { useWholeCatalog, type CatalogKind } from './queries'
import { ALL } from './words'

interface CatalogFilterProps {
  kind: CatalogKind
  label: string
  value: string
  onChange: (id: string) => void
}

/** Until the names are there, the filter of the address still counts. */
export function CatalogFilter({ kind, label, value, onChange }: CatalogFilterProps) {
  const { data = [] } = useWholeCatalog(kind)
  const isKnown = !value || data.some(({ id }) => id === value)
  return (
    <FilterSelect
      label={label}
      value={value}
      options={[
        ALL,
        ...data.map(({ id, name }) => [id, name] as const),
        ...(isKnown ? [] : [[value, '…'] as const]),
      ]}
      onChange={onChange}
    />
  )
}
