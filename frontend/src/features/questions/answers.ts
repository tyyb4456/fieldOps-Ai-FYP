import { z } from 'zod'
import type { Schemas } from '@/lib/api/client'

type FieldDetails = Schemas['FieldDetails']
export type Typed = Record<string, string>

const MAX_TEXT = 4000

function problemOf(field: FieldDetails, typed: string): string | null {
  const text = typed.trim()
  if (!text) return field.required ? 'This is required.' : null
  if (field.type === 'number' && !Number.isFinite(Number(text))) return 'Write a number.'
  if (text.length > MAX_TEXT) return `This is too long. Use at most ${MAX_TEXT} characters.`
  return null
}

/** Only for quick help. The backend checks the answers with the same field list. */
export const answerSchema = (fields: FieldDetails[]) =>
  // A choice without an answer has no value at all, which is fine for an optional one.
  z
    .record(
      z.string(),
      z.custom<string>(() => true),
    )
    .superRefine((typed, context) => {
      for (const field of fields) {
        const message = problemOf(field, typed[field.key] ?? '')
        if (message) context.addIssue({ code: 'custom', path: [field.key], message })
      }
    })

/** The typed text in the types that the question asks for. Blank ones are left out. */
export function toAnswers(fields: FieldDetails[], typed: Typed) {
  const answers: Schemas['AnswerSubmission']['answers'] = {}
  for (const { key, type } of fields) {
    const text = (typed[key] ?? '').trim()
    if (!text) continue
    if (type === 'number') answers[key] = Number(text)
    else if (type === 'boolean') answers[key] = text === 'true'
    else answers[key] = text
  }
  return answers
}
