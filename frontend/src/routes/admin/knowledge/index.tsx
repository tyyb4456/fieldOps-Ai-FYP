import { Route, Routes } from 'react-router'
import { NotFoundPage } from '@/routes/not-found'
import { AddDocument } from './add'
import { AddVersion } from './add-version'
import { KnowledgeDocument } from './document'
import { KnowledgeDocuments } from './documents'

export default function KnowledgeRoutes() {
  return (
    <Routes>
      <Route index element={<KnowledgeDocuments />} />
      <Route path="new" element={<AddDocument />} />
      <Route path=":documentId" element={<KnowledgeDocument />} />
      <Route path=":documentId/new-version" element={<AddVersion />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}
