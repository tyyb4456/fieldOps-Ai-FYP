import { FileText } from 'lucide-react'
import { Link, useLocation } from 'react-router'
import type { Schemas } from '@/lib/api/client'
import { originalPath } from './paths'
import { pagesOf } from './words'

type Shown = Schemas['SourceOut']
/** While an answer is written, nobody knows yet whether it can be opened. */
export type NamedSource = Pick<Shown, 'title' | 'version' | 'page_start' | 'page_end'>
type Source = NamedSource & Partial<Shown>

const LINK = 'font-medium text-foreground underline underline-offset-4'

/** What an answer or a finding is based on. */
export function Sources({ sources }: { sources: Source[] }) {
  return (
    <ul aria-label="Sources" className="flex flex-col gap-1 text-sm text-muted-foreground">
      {sources.map((source) => (
        <li
          key={`${source.title} ${source.version} ${source.page_start} ${source.page_end}`}
          className="flex items-start gap-1.5"
        >
          <FileText aria-hidden className="mt-0.5 size-4 shrink-0" />
          <span className="min-w-0 wrap-anywhere">
            <Name source={source} />
          </span>
        </li>
      ))}
    </ul>
  )
}

function Name({ source }: { source: Source }) {
  const { title, version, page_start, page_end, state, document_id, version_id } = source
  // The same person can be in two areas, and each has its own page for a document.
  const area = useLocation().pathname.startsWith('/admin') ? 'admin' : 'technician'
  const name = `${title}, ${version}, ${pagesOf(page_start, page_end).toLowerCase()}`
  const pathOf = (page: number) =>
    document_id && version_id
      ? originalPath(area, { documentId: document_id, versionId: version_id }, page)
      : null

  if (state === 'withdrawn') {
    return (
      <>
        <s>{name}</s> <strong>Withdrawn, do not use.</strong>
      </>
    )
  }
  if (state === 'replaced') {
    // The page can be another one there.
    const newer = pathOf(1)
    return (
      <>
        {name}.{' '}
        {newer ? (
          <Link to={newer} state={{ title }} className={LINK}>
            There is a newer version
          </Link>
        ) : (
          'It was replaced.'
        )}
      </>
    )
  }
  const path = pathOf(page_start)
  if (!path) return name
  return (
    <Link to={path} state={{ title }} className={LINK}>
      {name}
    </Link>
  )
}
