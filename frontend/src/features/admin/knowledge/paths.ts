const KNOWLEDGE = '/admin/knowledge'

export const knowledgePath = {
  home: KNOWLEDGE,
  add: `${KNOWLEDGE}/new`,
  document: (id: string) => `${KNOWLEDGE}/${id}`,
  edit: (id: string) => `${KNOWLEDGE}/${id}/edit`,
  text: (id: string, versionId: string, page = 1) =>
    `${KNOWLEDGE}/${id}/versions/${versionId}/text?page=${page}`,
  addVersion: (id: string) => `${KNOWLEDGE}/${id}/new-version`,
}
