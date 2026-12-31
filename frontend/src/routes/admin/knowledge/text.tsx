import { useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router'
import { Page } from '@/components/layout/page'
import { QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { knowledgePath } from '@/features/admin/knowledge/paths'
import { useDocument, useVersionText, type VersionText } from '@/features/admin/knowledge/queries'
import { PAGE_PROBLEMS, versionName } from '@/features/admin/knowledge/words'
import { Original } from '@/features/knowledge/original'
import { cn } from '@/lib/utils'

/** The text as it was read, and the original beside it if the admin wants, to compare them
 * before publishing. */
export function DocumentText() {
  const { documentId = '', versionId = '' } = useParams()
  const [parameters] = useSearchParams()
  const page = Math.max(1, Math.trunc(Number(parameters.get('page'))) || 1)
  const document = useDocument(documentId).data
  const version = document?.versions.find(({ id }) => id === versionId)
  const [showsOriginal, setShowsOriginal] = useState(false)
  const query = useVersionText({ documentId, versionId }, page)
  const pathOf = (number: number) => knowledgePath.text(documentId, versionId, number)
  return (
    <Page
      title="The text as it was read"
      back={{ to: knowledgePath.document(documentId), label: document?.title ?? 'Document' }}
    >
      <p className="mb-6 max-w-2xl text-muted-foreground">
        {version && `${versionName(version)}. `}
        Only this text can be searched. Compare a few pages with the original: tables, error codes
        and warnings matter most.
      </p>
      <Button
        variant="outline"
        className="mb-6"
        aria-pressed={showsOriginal}
        onClick={() => setShowsOriginal(!showsOriginal)}
      >
        Show the original
      </Button>
      <QueryState query={query}>
        {(text) => (
          <div className="flex flex-col gap-6">
            <Problems text={text} pathOf={pathOf} />
            <Turn text={text} pathOf={pathOf} />
            <div className={cn('grid gap-6', showsOriginal && 'xl:grid-cols-2')}>
              <section aria-label={`Page ${text.page}`} className="flex min-w-0 flex-col gap-3">
                {text.problem && (
                  <p className="rounded-lg bg-attention px-4 py-3 text-attention-foreground">
                    {PAGE_PROBLEMS[text.problem]}
                  </p>
                )}
                {text.text ? (
                  <div
                    dir="auto"
                    className="rounded-2xl border bg-card p-4 font-mono text-sm wrap-anywhere whitespace-pre-wrap"
                  >
                    {text.text}
                  </div>
                ) : (
                  !text.problem && <p>This page was not read yet. Come back in a few minutes.</p>
                )}
              </section>
              {showsOriginal && (
                <section aria-label="The original" className="min-w-0">
                  <Original documentId={documentId} versionId={versionId} page={text.page} />
                </section>
              )}
            </div>
          </div>
        )}
      </QueryState>
    </Page>
  )
}

interface PartProps {
  text: VersionText
  pathOf: (page: number) => string
}

function Turn({ text: { page, page_count }, pathOf }: PartProps) {
  return (
    <nav aria-label="Pages" className="flex flex-wrap items-center gap-3">
      {page > 1 ? (
        <Button asChild variant="outline">
          <Link to={pathOf(page - 1)}>Page before</Link>
        </Button>
      ) : (
        <Button variant="outline" disabled>
          Page before
        </Button>
      )}
      <p role="status" className="tabular-nums">
        Page {page} of {page_count}
      </p>
      {page < page_count ? (
        <Button asChild variant="outline">
          <Link to={pathOf(page + 1)}>Next page</Link>
        </Button>
      ) : (
        <Button variant="outline" disabled>
          Next page
        </Button>
      )}
    </nav>
  )
}

const MOST_LINKS = 20

function Problems({ text, pathOf }: PartProps) {
  const groups = [
    ['Could not be read', text.pages_not_read],
    ['Signs that nobody can search', text.pages_with_unreadable_signs],
    ['Without text', text.pages_without_text],
  ] as const
  const found = groups.filter(([, pages]) => pages.length > 0)
  if (found.length === 0) return <p>Every page that was read so far has text.</p>
  return (
    <section aria-label="Look at these pages" className="rounded-lg bg-muted px-4 py-3">
      <h2 className="font-medium">Look at these pages</h2>
      <ul className="mt-1 flex flex-col gap-1">
        {found.map(([name, pages]) => (
          <li key={name}>
            {name}:{' '}
            {pages.slice(0, MOST_LINKS).map((page, at) => (
              <span key={page}>
                {at > 0 && ', '}
                <Link
                  to={pathOf(page)}
                  aria-label={`Page ${page}`}
                  className="inline-block min-w-6 py-1 text-center font-medium underline underline-offset-4"
                >
                  {page}
                </Link>
              </span>
            ))}
            {pages.length > MOST_LINKS && ` and ${pages.length - MOST_LINKS} more`}
          </li>
        ))}
      </ul>
    </section>
  )
}
