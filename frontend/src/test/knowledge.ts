import type { Document, DocumentVersion } from '@/features/admin/knowledge/queries'

/** Made-up documents as an admin gets them. */

const AT = '2026-12-01T09:00:00Z'

type Change = Partial<Omit<DocumentVersion, 'operation'>> & {
  operation?: Partial<DocumentVersion['operation']>
}

export const version = ({ operation, ...change }: Change = {}): DocumentVersion => ({
  id: 'v1',
  number: 1,
  revision: null,
  status: 'checked',
  refusal: null,
  file_name: 'pump.pdf',
  size_bytes: 3 * 1024 * 1024,
  page_count: 44,
  uploaded_by: 'Sam Lee',
  created_at: AT,
  allowed_actions: [],
  ...change,
  operation: {
    id: 'o1',
    type: 'document_check',
    status: 'succeeded',
    stage: 'reading',
    problem: null,
    result: change.status ?? 'checked',
    refusal: change.refusal ?? null,
    document_id: 'd1',
    version_id: 'v1',
    created_at: AT,
    ended_at: AT,
    ...operation,
  },
})

export const waiting = version({
  status: 'quarantined',
  page_count: null,
  operation: { status: 'queued', stage: null, ended_at: null },
})

export const withoutScanner = version({
  status: 'quarantined',
  page_count: null,
  allowed_actions: ['check_again'],
  operation: { status: 'failed', stage: 'virus_scan', problem: 'scanner_unavailable' },
})

export const document = (change: Partial<Document> = {}): Document => ({
  id: 'd1',
  title: 'Pump P-1, service manual',
  doc_type: 'manual',
  audience: 'technical',
  publisher: 'Acme',
  language: 'en',
  equipment: [{ manufacturer: 'Acme', model: 'P-1' }],
  created_at: AT,
  versions: [version()],
  ...change,
})
