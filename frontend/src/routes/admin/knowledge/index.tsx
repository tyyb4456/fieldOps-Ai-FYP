import { Route, Routes } from 'react-router'
import { NotFoundPage } from '@/routes/not-found'
import { OriginalDocument } from '@/routes/knowledge/original'
import { AddDocument } from './add'
import { AddVersion } from './add-version'
import { KnowledgeDocument } from './document'
import { KnowledgeDocuments } from './documents'
import { EditDocument } from './edit'
import { SearchDocuments } from './search'
import { DocumentText } from './text'

export default function KnowledgeRoutes() {
  return (
    <Routes>
      <Route index element={<KnowledgeDocuments />} />
      <Route path="new" element={<AddDocument />} />
      <Route path="search" element={<SearchDocuments />} />
      <Route path=":documentId" element={<KnowledgeDocument />} />
      <Route path=":documentId/edit" element={<EditDocument />} />
      <Route path=":documentId/versions/:versionId/text" element={<DocumentText />} />
      <Route
        path=":documentId/versions/:versionId/original"
        element={<OriginalDocument area="admin" />}
      />
      <Route path=":documentId/new-version" element={<AddVersion />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}
