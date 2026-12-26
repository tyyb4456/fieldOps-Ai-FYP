import { Link, useParams } from 'react-router'
import { Facts } from '@/components/facts'
import { Page } from '@/components/layout/page'
import { Section } from '@/components/section'
import { QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { knowledgePath } from '@/features/admin/knowledge/paths'
import { useDocument, type Document } from '@/features/admin/knowledge/queries'
import { VersionCard } from '@/features/admin/knowledge/version-card'
import { AUDIENCES, DOC_TYPES, equipmentOf, languageName } from '@/features/admin/knowledge/words'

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
            <VersionCard
              key={version.id}
              documentId={document.id}
              version={version}
              published={document.versions.find(({ status }) => status === 'published')}
            />
          ))}
        </ul>
      </Section>
      <Section
        title="About this document"
        action={
          <Button asChild variant="outline" size="sm">
            <Link to={knowledgePath.edit(document.id)}>Edit the details</Link>
          </Button>
        }
      >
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
