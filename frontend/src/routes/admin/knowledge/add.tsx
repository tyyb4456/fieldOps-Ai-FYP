import { useNavigate } from 'react-router'
import { Page } from '@/components/layout/page'
import { DocumentForm } from '@/features/admin/knowledge/document-form'
import { knowledgePath } from '@/features/admin/knowledge/paths'

export function AddDocument() {
  const navigate = useNavigate()
  return (
    <Page title="Add a document" back={{ to: knowledgePath.home, label: 'Knowledge' }}>
      <DocumentForm onDone={(id) => void navigate(knowledgePath.document(id))} />
    </Page>
  )
}
