import { useState, type FormEvent } from 'react'
import { Link, useLocation, useNavigate } from 'react-router'
import { EmptyState, QueryState } from '@/components/states'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { originalPath, type KnowledgeArea } from './paths'
import { useKnowledgeSearch, type Found, type FoundPart } from './queries'
import { DOC_TYPES, pagesOf } from './words'

/** As the API allows it. */
const MAX_LENGTH = 300

const questionIn = (state: unknown) =>
  typeof state === 'object' && state && 'question' in state ? String(state.question) : ''

/** The question is kept for "back", but not in the address: people write names into it. */
export function KnowledgeSearch({ area }: { area: KnowledgeArea }) {
  const asked = questionIn(useLocation().state)
  const navigate = useNavigate()
  const [text, setText] = useState(asked)
  const query = useKnowledgeSearch(asked)

  const search = (event: FormEvent) => {
    event.preventDefault()
    const question = text.trim()
    if (question === asked) void (question && query.refetch())
    else void navigate('.', { replace: true, state: { question } })
  }
  return (
    <>
      <form role="search" onSubmit={search} className="mb-6 flex max-w-2xl flex-col gap-2">
        <Label htmlFor="question">Error code, part number or question</Label>
        <div className="flex gap-2">
          <Input
            id="question"
            type="search"
            autoComplete="off"
            maxLength={MAX_LENGTH}
            required
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
          <Button type="submit">Search</Button>
        </div>
        <p className="text-sm text-muted-foreground">
          The documents are in English, so search in English.
        </p>
      </form>
      {asked && (
        <QueryState query={query}>{(found) => <Results found={found} area={area} />}</QueryState>
      )}
    </>
  )
}

function Results({ found, area }: { found: Found; area: KnowledgeArea }) {
  const { items, identifiers_not_found, complete } = found
  return (
    <div className="flex flex-col gap-4">
      {!complete && (
        <p className="max-w-2xl rounded-lg bg-attention px-4 py-3 text-attention-foreground">
          The search is not fully available now. It finds exact codes, and it can miss other text.
        </p>
      )}
      {identifiers_not_found.length > 0 && (
        <p>No document has the code {identifiers_not_found.join(', ')}.</p>
      )}
      {items.length === 0 ? (
        complete && (
          <EmptyState title="Nothing was found">
            Try the exact code, or other words. Only published documents are searched.
          </EmptyState>
        )
      ) : (
        <ul aria-label="Results" className="flex flex-col gap-3">
          {items.map((part) => (
            <Part
              key={`${part.version_id}-${part.page_start}-${part.excerpt}`}
              {...{ part, area }}
            />
          ))}
        </ul>
      )}
    </div>
  )
}

function Part({ part, area }: { part: FoundPart; area: KnowledgeArea }) {
  const pages = pagesOf(part.page_start, part.page_end)
  const models = part.equipment.map(({ manufacturer, model }) => `${manufacturer} ${model}`)
  return (
    <li className="flex flex-col items-start gap-3 rounded-2xl border bg-card p-4">
      <div>
        <h2 className="font-semibold wrap-anywhere">{part.title}</h2>
        <p className="text-sm wrap-anywhere text-muted-foreground">
          {[part.version, pages, part.section].filter(Boolean).join(' · ')}
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Badge variant="secondary">{DOC_TYPES[part.doc_type]}</Badge>
        <span className="wrap-anywhere">
          {models.length > 0 ? `For ${models.join(', ')}` : 'For all equipment'}
        </span>
      </div>
      {/* Text of a stranger: never as HTML. */}
      <p dir="auto" className="max-w-prose wrap-anywhere whitespace-pre-line">
        {part.excerpt}
        {part.is_cut && ' …'}
      </p>
      {part.low_quality && (
        <p className="text-sm">Some signs on this page could not be read. Look at the document.</p>
      )}
      <Button asChild variant="outline">
        <Link
          to={originalPath(
            area,
            { documentId: part.document_id, versionId: part.version_id },
            part.page_start,
          )}
          state={{ title: part.title }}
          aria-label={`Open the document ${part.title}, page ${part.page_start}`}
        >
          Open the document
        </Link>
      </Button>
    </li>
  )
}
