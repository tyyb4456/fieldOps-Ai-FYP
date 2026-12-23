import { z } from 'zod'
import { optionalText } from '@/components/forms/use-action-form'
import type { Schemas } from '@/lib/api/client'

/** The form has text. The API has lists, with one entry for each line. */

const MAX_ENTRIES = 50
const MAX_ENTRY = 1000
const MAX_TEXT = 4000

const toEntries = (text: string) =>
  text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)

const entries = z
  .string()
  .refine(
    (text) => toEntries(text).length <= MAX_ENTRIES,
    `This is too long. Use at most ${MAX_ENTRIES} lines.`,
  )
  .refine(
    (text) => toEntries(text).every((entry) => entry.length <= MAX_ENTRY),
    `One line is too long. Use at most ${MAX_ENTRY} characters in a line.`,
  )

const requiredEntries = (missing: string) =>
  entries.refine((text) => toEntries(text).length > 0, missing)

/** Only for quick help. The backend decides what a complete report needs. */
export const reportSchema = z
  .object({
    // Without a choice, the browser has no value at all.
    outcome: z.string('Choose an answer.').min(1, 'Choose an answer.'),
    outcome_explanation: optionalText(MAX_TEXT),
    work_performed: requiredEntries('Write what you did.'),
    observations: requiredEntries('Write what you saw.'),
    parts_used: entries,
    technician_notes: optionalText(MAX_TEXT),
  })
  .refine(
    ({ outcome, outcome_explanation: why }) => outcome !== 'not_fixed' || why.trim().length > 0,
    {
      path: ['outcome_explanation'],
      message: 'Write why it is not fixed.',
      // Also when other fields have problems, so everything is named at once.
      when: () => true,
    },
  )

export type ReportValues = z.infer<typeof reportSchema>

type Start = Schemas['ReportStartOut'] | null

/** What was reported before and written down since, so nobody types it again. */
export const startValues = (start: Start): ReportValues => ({
  outcome: start?.outcome ?? '',
  outcome_explanation: start?.outcome_explanation ?? '',
  work_performed: start?.work_performed.join('\n') ?? '',
  observations: start?.observations.join('\n') ?? '',
  parts_used: start?.parts_used.join('\n') ?? '',
  technician_notes: start?.technician_notes ?? '',
})

export const hasRecorded = (start: Start) =>
  !!start && [start.work_performed, start.observations, start.parts_used].some((one) => one.length)

export const toReport = (
  values: ReportValues,
): Omit<Schemas['CompletionBody'], 'expected_version'> => ({
  outcome: values.outcome as Schemas['CompletionOutcome'],
  // It may have been typed before the answer was changed to "fixed".
  outcome_explanation: values.outcome === 'not_fixed' ? values.outcome_explanation.trim() : null,
  work_performed: toEntries(values.work_performed),
  observations: toEntries(values.observations),
  parts_used: toEntries(values.parts_used),
  technician_notes: values.technician_notes.trim() || null,
})
