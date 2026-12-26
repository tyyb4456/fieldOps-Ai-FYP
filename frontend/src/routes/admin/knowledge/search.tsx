import { Page } from '@/components/layout/page'
import { knowledgePath } from '@/features/admin/knowledge/paths'
import { KnowledgeSearch } from '@/features/knowledge/search'

export function SearchDocuments() {
  return (
    <Page title="Search in the documents" back={{ to: knowledgePath.home, label: 'Knowledge' }}>
      <p className="mb-6 max-w-2xl text-muted-foreground">
        This is what technicians find. Try the codes and questions that they ask most often.
      </p>
      <KnowledgeSearch area="admin" />
    </Page>
  )
}
