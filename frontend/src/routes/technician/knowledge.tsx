import { Page } from '@/components/layout/page'
import { KnowledgeSearch } from '@/features/knowledge/search'

export function TechnicianKnowledge() {
  return (
    <Page title="Knowledge">
      <p className="mb-6 max-w-2xl text-muted-foreground">
        Search in the manuals and parts lists that your office has published.
      </p>
      <KnowledgeSearch area="technician" />
    </Page>
  )
}
