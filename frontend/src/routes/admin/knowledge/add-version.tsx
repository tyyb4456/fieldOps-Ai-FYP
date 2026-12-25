import { useNavigate, useParams } from 'react-router'
import { Page } from '@/components/layout/page'
import { QueryState } from '@/components/states'
import { knowledgePath } from '@/features/admin/knowledge/paths'
import { useDocument } from '@/features/admin/knowledge/queries'
import { VersionForm } from '@/features/admin/knowledge/version-form'

export function AddVersion() {
  const { documentId = '' } = useParams()
  const navigate = useNavigate()
  const query = useDocument(documentId)
  const path = knowledgePath.document(documentId)
  return (
    <Page title="Upload a new version" back={{ to: path, label: query.data?.title ?? 'Document' }}>
      <QueryState query={query}>
        {({ title }) => (
          <div className="flex flex-col gap-6">
            <p className="max-w-2xl wrap-anywhere text-muted-foreground">
              A newer file of “{title}”. The earlier versions stay in the list.
            </p>
            <VersionForm documentId={documentId} onDone={() => void navigate(path)} />
          </div>
        )}
      </QueryState>
    </Page>
  )
}
