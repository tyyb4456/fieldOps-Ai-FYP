import { Link, useParams } from 'react-router'
import { DateTime } from '@/components/date-time'
import { Facts } from '@/components/facts'
import { FormError } from '@/components/forms/form-error'
import { Page } from '@/components/layout/page'
import { Section } from '@/components/section'
import { QueryState } from '@/components/states'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { knowledgePath } from '@/features/admin/knowledge/paths'
import {
  useCheckAgain,
  useDocument,
  type Document,
  type DocumentVersion,
} from '@/features/admin/knowledge/queries'
import {
  AUDIENCES,
  DOC_TYPES,
  equipmentOf,
  languageName,
  PROBLEMS,
  REFUSALS,
  stateOf,
  versionName,
} from '@/features/admin/knowledge/words'
import { size } from '@/features/files/words'
import { messageOf } from '@/lib/api/errors'

export function KnowledgeDocument() {
  const { documentId = '' } = useParams()
  const query = useDocument(documentId)
  return (
    <Page
      title={query.data?.title ?? 'Document'}
      back={{ to: knowledgePath.home, label: 'Knowledge' }}
      action={
        query.data && (
          <Button asChild variant="outline">
            <Link to={knowledgePath.addVersion(documentId)}>Upload a new version</Link>
          </Button>
        )
      }
    >
      <QueryState query={query}>{(document) => <Details document={document} />}</QueryState>
    </Page>
  )
}

function Details({ document }: { document: Document }) {
  const equipment = equipmentOf(document)
  return (
    <div className="flex flex-col gap-8">
      <Section title="Versions">
        <ul aria-label="Versions" className="flex flex-col gap-3">
          {document.versions.map((version) => (
            <Version key={version.id} documentId={document.id} version={version} />
          ))}
        </ul>
      </Section>
      <Section title="About this document">
        <Facts
          facts={[
            { label: 'Kind', value: DOC_TYPES[document.doc_type] },
            { label: 'For', value: AUDIENCES[document.audience] },
            {
              label: 'Equipment',
              value:
                equipment.length === 0 ? (
                  'All equipment'
                ) : (
                  <ul>
                    {equipment.map((name) => (
                      <li key={name}>{name}</li>
                    ))}
                  </ul>
                ),
            },
            { label: 'Publisher', value: document.publisher ?? 'Not given' },
            { label: 'Language', value: languageName(document.language) },
          ]}
        />
      </Section>
    </div>
  )
}

interface VersionProps {
  documentId: string
  version: DocumentVersion
}

function Version({ documentId, version }: VersionProps) {
  const { file_name, size_bytes, page_count, uploaded_by, created_at } = version
  return (
    <li className="flex flex-col items-start gap-3 rounded-lg border bg-card p-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h3 className="font-semibold wrap-anywhere">{versionName(version)}</h3>
        {/* A screen reader says it when the check comes to its end. */}
        <span role="status">
          <StatusBadge {...stateOf(version)} />
        </span>
      </div>
      <Explanation version={version} />
      <div className="text-sm text-muted-foreground">
        <p className="wrap-anywhere">
          {[
            file_name,
            size(size_bytes),
            page_count && `${page_count} ${page_count === 1 ? 'page' : 'pages'}`,
          ]
            .filter(Boolean)
            .join(' · ')}
        </p>
        <p>
          {uploaded_by}, <DateTime at={created_at} />
        </p>
      </div>
      {version.allowed_actions.includes('check_again') && (
        <CheckAgain documentId={documentId} versionId={version.id} />
      )}
    </li>
  )
}

function Explanation({ version: { status, refusal, operation } }: { version: DocumentVersion }) {
  if (refusal) return <p>{REFUSALS[refusal]}</p>
  if (operation.problem) return <p>{PROBLEMS[operation.problem]}</p>
  if (status === 'checked') return <p>The file is good. It cannot be searched yet.</p>
  return <p>Viruses, password, pages and text are checked. You can leave this page. It goes on.</p>
}

function CheckAgain({ documentId, versionId }: { documentId: string; versionId: string }) {
  const action = useCheckAgain(documentId, versionId)
  return (
    <>
      <FormError>{action.error && messageOf(action.error)}</FormError>
      <Button variant="outline" disabled={action.isPending} onClick={() => action.mutate()}>
        Check again
      </Button>
    </>
  )
}
