import type { Document, DocumentVersion, VersionText } from '@/features/admin/knowledge/queries'
import type { Found, FoundPart } from '@/features/knowledge/queries'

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
  is_ready: false,
  warnings: [],
  published_at: null,
  superseded_at: null,
  revoked_at: null,
  revoke_reason: null,
  file_deleted: false,
  allowed_actions: [],
  ...change,
  operation: {
    id: 'o1',
    type: 'document_check',
    status: 'succeeded',
    stage: 'reading',
    problem: null,
    done: null,
    total: null,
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

const preparation = { type: 'document_preparation', stage: 'embedding' } as const

export const inPreparation = version({
  allowed_actions: ['revoke'],
  operation: {
    ...preparation,
    status: 'processing',
    stage: 'extracting',
    done: 20,
    total: 44,
    ended_at: null,
  },
})

export const ready = (change: Change = {}) =>
  version({
    is_ready: true,
    allowed_actions: ['publish', 'prepare', 'revoke'],
    operation: preparation,
    ...change,
  })

export const published = (change: Change = {}) =>
  ready({
    status: 'published',
    published_at: AT,
    allowed_actions: ['prepare', 'revoke'],
    ...change,
  })

export const pageText = (change: Partial<VersionText> = {}): VersionText => ({
  page: 1,
  page_count: 44,
  text: '# Error codes',
  problem: null,
  pages_not_read: [],
  pages_without_text: [],
  pages_with_unreadable_signs: [],
  ...change,
})

export const document = (change: Partial<Document> = {}): Document => ({
  id: 'd1',
  version: 1,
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

export const part = (change: Partial<FoundPart> = {}): FoundPart => ({
  document_id: 'd1',
  version_id: 'v1',
  title: 'Pump P-1, service manual',
  version: 'Rev. B',
  doc_type: 'manual',
  section: 'Error codes',
  page_start: 12,
  page_end: 13,
  excerpt: 'E4 means that the pump runs dry.',
  is_cut: false,
  equipment: [{ manufacturer: 'Acme', model: 'P-1' }],
  applies: null,
  low_quality: false,
  ...change,
})

export const found = (change: Partial<Found> = {}): Found => ({
  items: [part()],
  identifiers_not_found: [],
  complete: true,
  ...change,
})

/** The server says what the type is, and the app does not believe it. */
export const pdfFile = () =>
  new Response('%PDF-1.7 %%EOF', { headers: { 'Content-Type': 'text/html' } })

/** A wide window of a browser with a viewer. The test browser has neither. */
export function showsPdfs(hasViewer = true) {
  const made: Blob[] = []
  Object.defineProperty(navigator, 'pdfViewerEnabled', { value: hasViewer, configurable: true })
  vi.spyOn(window, 'matchMedia').mockImplementation(
    (media) => ({ matches: true, media, addEventListener() {}, removeEventListener() {} }) as never,
  )
  URL.createObjectURL = (content) => {
    made.push(content as Blob)
    return 'blob:pdf'
  }
  URL.revokeObjectURL = () => {}
  return made
}
