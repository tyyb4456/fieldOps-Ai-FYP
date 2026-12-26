import { useLocation, useNavigate, useParams, useSearchParams } from 'react-router'
import { Page } from '@/components/layout/page'
import { Button } from '@/components/ui/button'
import { Original } from '@/features/knowledge/original'
import { searchPath, type KnowledgeArea } from '@/features/knowledge/paths'

const titleIn = (state: unknown) =>
  typeof state === 'object' && state && 'title' in state ? String(state.title) : 'Document'

/** Where a result of the search and a source of an answer lead. */
export function OriginalDocument({ area }: { area: KnowledgeArea }) {
  const { documentId = '', versionId = '' } = useParams()
  const [parameters] = useSearchParams()
  const { state, key } = useLocation()
  const navigate = useNavigate()
  const page = Math.max(1, Math.trunc(Number(parameters.get('page'))) || 1)
  return (
    <Page
      title={titleIn(state)}
      action={
        <Button
          variant="outline"
          // Opened by a link of its own, there is nothing to go back to.
          onClick={() => void (key === 'default' ? navigate(searchPath(area)) : navigate(-1))}
        >
          Go back
        </Button>
      }
    >
      <Original documentId={documentId} versionId={versionId} page={page} />
    </Page>
  )
}
