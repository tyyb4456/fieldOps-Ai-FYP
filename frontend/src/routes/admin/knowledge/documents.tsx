import { Link } from 'react-router'
import { DateTime } from '@/components/date-time'
import { FilterSelect } from '@/components/filter-select'
import { LoadMore } from '@/components/load-more'
import { Page } from '@/components/layout/page'
import { RecordList } from '@/components/record-list'
import { SearchField } from '@/components/search-field'
import { EmptyState, QueryState } from '@/components/states'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { knowledgePath } from '@/features/admin/knowledge/paths'
import { useDocuments, type Document } from '@/features/admin/knowledge/queries'
import {
  AUDIENCES,
  DOC_TYPES,
  equipmentOf,
  stateOf,
  STATUSES,
} from '@/features/admin/knowledge/words'
import { searchPath } from '@/features/knowledge/paths'
import { oneOf, useFilters } from '@/lib/use-filters'

const optionsOf = (words: Record<string, string>) =>
  [['', 'All'], ...Object.entries(words)] as [string, string][]
const keysOf = <Key extends string>(words: Record<Key, string>) => Object.keys(words) as Key[]

/** What the list says of the equipment: the first model, and how many more. */
function shortEquipment(document: Document) {
  const [first, ...others] = equipmentOf(document)
  if (!first) return 'All equipment'
  return others.length > 0 ? `${first} and ${others.length} more` : first
}

export function KnowledgeDocuments() {
  const [parameters, filter] = useFilters()
  const text = parameters.get('q') ?? ''
  const status = oneOf(parameters.get('status'), keysOf(STATUSES))
  const kind = oneOf(parameters.get('kind'), keysOf(DOC_TYPES))
  const audience = oneOf(parameters.get('audience'), keysOf(AUDIENCES))
  const query = useDocuments({ q: text || undefined, status, doc_type: kind, audience })
  const isFiltered = !!(text || status || kind || audience)

  return (
    <Page
      title="Knowledge"
      action={
        <div className="flex flex-wrap gap-2">
          <Button asChild variant="outline">
            <Link to={searchPath('admin')}>Search in the documents</Link>
          </Button>
          <Button asChild>
            <Link to={knowledgePath.add}>Add document</Link>
          </Button>
        </div>
      }
    >
      <p className="mb-6 max-w-2xl text-muted-foreground">
        Manuals and parts lists as PDF files. Every file is checked and prepared first, and only
        what you publish can be found.
      </p>
      <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-[2fr_1fr_1fr_1fr]">
        <div className="col-span-2 lg:col-span-1">
          <SearchField
            label="Search by title, publisher or model"
            value={text}
            onChange={(q) => filter({ q })}
          />
        </div>
        <FilterSelect
          label="Status"
          value={status ?? ''}
          options={optionsOf(STATUSES)}
          onChange={(next) => filter({ status: next })}
        />
        <FilterSelect
          label="Kind"
          value={kind ?? ''}
          options={optionsOf(DOC_TYPES)}
          onChange={(next) => filter({ kind: next })}
        />
        <div className="col-span-2 lg:col-span-1">
          <FilterSelect
            label="For"
            value={audience ?? ''}
            options={optionsOf(AUDIENCES)}
            onChange={(next) => filter({ audience: next })}
          />
        </div>
      </div>
      <QueryState
        query={query}
        isEmpty={(documents) => documents.length === 0}
        empty={
          isFiltered ? (
            <EmptyState title="Nothing was found">Try other words or other filters.</EmptyState>
          ) : (
            <EmptyState title="There are no documents yet">
              Start with the manual of the equipment that you repair most often.
            </EmptyState>
          )
        }
      >
        {(documents) => (
          <>
            <RecordList
              label="Documents"
              items={documents}
              keyOf={({ id }) => id}
              linkTitle="Title"
              link={({ id, title }) => ({ to: knowledgePath.document(id), text: title })}
              columns={[
                {
                  title: 'Kind',
                  cell: ({ doc_type }) => DOC_TYPES[doc_type],
                  className: 'whitespace-nowrap',
                },
                { title: 'Equipment', cell: shortEquipment },
                { title: 'For', cell: ({ audience: who }) => AUDIENCES[who] },
                { title: 'Status', cell: ({ versions }) => <State versions={versions} /> },
                {
                  title: 'Uploaded',
                  cell: ({ versions }) => versions[0] && <DateTime at={versions[0].created_at} />,
                },
              ]}
              card={(document) => (
                <div className="mt-2 flex flex-col items-start gap-2 text-sm">
                  <State versions={document.versions} />
                  <p className="wrap-anywhere">
                    {DOC_TYPES[document.doc_type]}, {shortEquipment(document)}
                  </p>
                  <p className="text-muted-foreground">{AUDIENCES[document.audience]}</p>
                </div>
              )}
            />
            <LoadMore query={query} />
          </>
        )}
      </QueryState>
    </Page>
  )
}

/** Of the newest version, and of an earlier one that is published. */
function State({ versions: [newest, published] }: Pick<Document, 'versions'>) {
  if (!newest) return null
  return (
    <span className="flex flex-col items-start gap-1">
      <StatusBadge {...stateOf(newest)} />
      {published && (
        <span className="text-xs text-muted-foreground">
          Version {published.number} is published
        </span>
      )}
    </span>
  )
}
