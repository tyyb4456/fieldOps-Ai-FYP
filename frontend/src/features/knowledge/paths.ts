/** Who searches in the documents. Customers only get answers from them. */
export type KnowledgeArea = 'admin' | 'technician'

const home = (area: KnowledgeArea) => `/${area}/knowledge`

export const searchPath = (area: KnowledgeArea) =>
  area === 'admin' ? `${home(area)}/search` : home(area)

export const originalPath = (
  area: KnowledgeArea,
  { documentId, versionId }: { documentId: string; versionId: string },
  page = 1,
) => `${home(area)}/${documentId}/versions/${versionId}/original?page=${page}`
