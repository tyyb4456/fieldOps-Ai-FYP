import type { Schemas } from '@/lib/api/client'

/** Lines are named by their place in the technician's report. */
export type ReportChoices = Required<Schemas['CustomerReportChoices']>

/** The same as without any choice: the work and the parts. */
export const NO_CHOICES: ReportChoices = {
  hidden_work: [],
  hidden_parts: [],
  shown_observations: [],
  file_ids: [],
}

const count = (number: number, one: string, more: string) =>
  number === 0 ? [] : [`${number} ${number === 1 ? one : more}`]

/** "2 lines of the work, 1 part": to read once more before it is sent. */
export function summaryOf(report: Schemas['ReportOut'], choices: ReportChoices) {
  return [
    ...count(
      report.work_performed.length - choices.hidden_work.length,
      'line of the work',
      'lines of the work',
    ),
    ...count(report.parts_used.length - choices.hidden_parts.length, 'part', 'parts'),
    ...count(choices.shown_observations.length, 'thing that was seen', 'things that were seen'),
    ...count(choices.file_ids.length, 'photo or file', 'photos and files'),
  ].join(', ')
}
