const KNOWLEDGE = '/admin/knowledge'

export const knowledgePath = {
  home: KNOWLEDGE,
  add: `${KNOWLEDGE}/new`,
  document: (id: string) => `${KNOWLEDGE}/${id}`,
  addVersion: (id: string) => `${KNOWLEDGE}/${id}/new-version`,
}
