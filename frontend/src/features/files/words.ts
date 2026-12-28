import type { Schemas } from '@/lib/api/client'

/** The same as the backend's (ADR 0008). It decides: these only save a person a wait. */
export const MAX_FILE_BYTES = 10 * 1024 * 1024
export const MAX_FILES = 20
export const ACCEPTED = ['image/jpeg', 'image/png', 'image/webp', 'application/pdf']
export const ACCEPT = [...ACCEPTED, '.jpg', '.jpeg', '.png', '.webp', '.pdf'].join(',')

export const ALLOWED_TEXT = 'Photos (JPEG, PNG, WebP) and PDF files, up to 10 MB each.'

/** Where a file belongs. */
export const USED_FOR: Record<Schemas['FileUse'], string> = {
  complaint: 'With the complaint',
  job: 'From the job',
  note: 'With added details',
  answer: 'With an answer',
  not_fixed: 'With “still a problem”',
  reopen: 'With the reopening',
  report: 'With the report',
}

export const BY: Record<Schemas['FileOut']['by'], string> = {
  customer: 'From the customer',
  technician: 'From the technician',
}

/** Why a file cannot be opened. Null: it can. */
export function whyClosed({ state, refusal }: Pick<Schemas['FileOut'], 'state' | 'refusal'>) {
  if (state === 'checking') return 'Being checked for viruses. It can be opened after that.'
  if (state !== 'refused') return null
  switch (refusal) {
    case 'virus':
      return 'Refused: the virus check found something. The file was deleted.'
    case 'encrypted':
      return 'Refused: this PDF is protected, so it could not be checked. Send it again without protection.'
    default:
      return 'Refused: the file could not be checked and is gone. Send it again if it is needed.'
  }
}

export function size(bytes: number) {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

/** What is wrong before anything is sent. Null: it can be sent. */
export function checkFile(file: File): string | null {
  const named = /\.(jpe?g|png|webp|pdf)$/i.test(file.name)
  if (!ACCEPTED.includes(file.type) && !(file.type === '' && named)) {
    return 'This type of file is not possible. Use a photo (JPEG, PNG, WebP) or a PDF file.'
  }
  if (file.size > MAX_FILE_BYTES) return 'This file is larger than 10 MB.'
  if (file.size === 0) return 'This file is empty.'
  return null
}

/** What a screen reader says of a photo: what it shows, if the sender said so. */
export function altText(file: Pick<Schemas['FileOut'], 'file_name' | 'description'>) {
  const what = file.description ? `: ${file.description}` : ''
  return `Photo ${file.file_name}${what}`
}
