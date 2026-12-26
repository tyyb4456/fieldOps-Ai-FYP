import { useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'
import { Page } from '@/components/layout/page'
import { QueryState } from '@/components/states'
import { EditForm } from '@/features/admin/knowledge/edit-form'
import { knowledgePath } from '@/features/admin/knowledge/paths'
import { useDocument } from '@/features/admin/knowledge/queries'

export function EditDocument() {
  const { documentId = '' } = useParams()
  const navigate = useNavigate()
  const query = useDocument(documentId)
  const path = knowledgePath.document(documentId)
  return (
    <Page title="Edit the details" back={{ to: path, label: query.data?.title ?? 'Document' }}>
      <QueryState query={query}>
        {(document) => (
          <EditForm
            document={document}
            onDone={() => {
              toast.success('The details were saved.')
              void navigate(path)
            }}
          />
        )}
      </QueryState>
    </Page>
  )
}
