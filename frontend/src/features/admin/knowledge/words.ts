/** The documents of the knowledge base in words for an admin. */

import type { StatusWords } from '@/components/status-badge'
import type { Schemas } from '@/lib/api/client'
import type { Document, DocumentVersion } from './queries'

export const MAX_FILE_BYTES = 50 * 1024 * 1024

export const DOC_TYPES: Record<Schemas['DocType'], string> = {
  manual: 'Manual',
  parts: 'Parts list',
}

export const AUDIENCES: Record<Schemas['Audience'], string> = {
  technical: 'Technicians and admins',
  customer: 'Customers too',
}

export const LANGUAGES = [
  ['en', 'English'],
  ['de', 'German'],
  ['fr', 'French'],
  ['es', 'Spanish'],
  ['it', 'Italian'],
  ['pt', 'Portuguese'],
  ['ar', 'Arabic'],
  ['ur', 'Urdu'],
] as const

export const languageName = (code: string) =>
  LANGUAGES.find(([known]) => known === code)?.[1] ?? code

export const STATUSES: Record<Schemas['VersionStatus'], string> = {
  quarantined: 'Not checked yet',
  checked: 'Not published yet',
  published: 'Published',
  superseded: 'Replaced',
  revoked: 'Revoked',
  rejected: 'Refused',
}

/** Where a version is. What failed, and what can be published, waits for the admin. */
export function stateOf({ status, operation, is_ready }: DocumentVersion): StatusWords {
  if (status === 'published') return { label: STATUSES.published, tone: 'success' }
  if (status === 'rejected') return { label: STATUSES.rejected, tone: 'danger' }
  if (status === 'superseded' || status === 'revoked') {
    return { label: STATUSES[status], tone: 'ended' }
  }
  if (status === 'checked') {
    if (operation.status === 'queued') return { label: 'Waiting to be prepared', tone: 'neutral' }
    if (operation.status === 'processing') return { label: 'Being prepared', tone: 'neutral' }
    return is_ready
      ? { label: 'Ready to publish', tone: 'attention' }
      : { label: 'Not prepared', tone: 'attention' }
  }
  switch (operation.status) {
    case 'queued':
      return { label: 'Waiting for the check', tone: 'neutral' }
    case 'processing':
      return { label: 'Being checked', tone: 'neutral' }
    default:
      return { label: 'Check did not work', tone: 'attention' }
  }
}

/** What is wrong with the file, and what helps. */
export const REFUSALS: Record<Schemas['Refusal'], string> = {
  virus:
    'The virus scanner found something in this file. Do not open it, and get the document again from its publisher.',
  file_missing:
    'The file is gone. A virus protection on the server may have taken it away. Get the document again from its publisher.',
  unreadable: 'This file is damaged, or it is not a real PDF. Download or export it again.',
  password: 'This PDF is protected by a password. Upload a version that opens without one.',
  too_many_pages: 'This PDF has more than 500 pages. Split it into parts and upload each of them.',
  no_text:
    'This PDF is a scan: its pages are pictures without text. Upload a version whose text can be selected.',
}

type Problem = Schemas['JobProblem']

/** Why nobody knows yet whether the file is good. */
const CHECK_PROBLEMS: Partial<Record<Problem, string>> = {
  scanner_unavailable:
    'No virus scanner is available on the server. Ask the person who runs it to set one up, and then check the file again.',
  scan_failed: 'The virus scan did not work. Check the file again.',
  limit_reached:
    'Reading this PDF took too long or needed too much memory. Check it again, or upload a smaller version.',
  reading_failed: 'Reading this PDF broke off. Check it again, or upload another version.',
  gave_up: 'The check was started several times and never finished. Check the file again.',
}

/** Why the text of a good file is not ready. */
const PREPARATION_PROBLEMS: Partial<Record<Problem, string>> = {
  embedder_unavailable:
    'The model that prepares texts for the search is not set up on the server. Ask the person who runs it, and then prepare this version again.',
  file_missing: 'The file is gone from the server. Upload it again as a new version.',
  no_text:
    'More than half of the pages have no text that can be read. Upload a version whose text can be selected.',
  too_much_text: 'This document has too much text. Split it into parts and upload each of them.',
  reading_failed:
    'Too many pages could not be read. Prepare it again, or upload another version of the file.',
  gave_up: 'The preparation was started several times and got nowhere. Prepare it again.',
  cancelled: 'The preparation was stopped. Prepare it again.',
}

export const problemWords = ({ type, problem }: DocumentVersion['operation']) =>
  problem &&
  ((type === 'document_check' ? CHECK_PROBLEMS : PREPARATION_PROBLEMS)[problem] ??
    'This is a problem on our side. Try it again.')

/** What an admin should look at before publishing. */
export const WARNINGS: Record<Schemas['TextWarning'], string> = {
  pages_not_read: 'Some pages could not be read at all.',
  many_pages_without_text: 'More than one page in ten has no text.',
  unreadable_signs: 'Some pages have signs that nobody can search.',
}

export const PAGE_PROBLEMS: Record<Schemas['PageProblem'], string> = {
  not_read: 'This page could not be read. Nobody will find what it says.',
  no_text: 'This page has no text, or almost none. It may be a picture.',
  unreadable_signs:
    'Most of this page became signs that nobody can search. A part of the document uses a font that hides its letters.',
}

/** What is wrong before anything is sent. Undefined: it can be sent. */
export function problemOf(file: File | null) {
  if (!file) return 'Choose a file first.'
  if (file.type !== 'application/pdf' && !/\.pdf$/i.test(file.name)) {
    return 'Only PDF files can be added.'
  }
  if (file.size === 0) return 'This file is empty.'
  if (file.size > MAX_FILE_BYTES) return 'This file is larger than 50 MB.'
  return undefined
}

export const equipmentOf = ({ equipment }: Document) =>
  equipment.map(({ manufacturer, model }) => `${manufacturer} ${model}`)

/** "Version 2 (Rev. B)" */
export const versionName = ({ number, revision }: DocumentVersion) =>
  revision ? `Version ${number} (${revision})` : `Version ${number}`
