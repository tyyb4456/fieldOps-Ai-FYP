import type { NotificationType } from './queries'

/** Every text of a notification is here, so that it can be translated later (ADR 0015). */
export const TITLES: Record<NotificationType, string> = {
  complaint_accepted: 'We accepted your complaint',
  complaint_not_accepted: 'We did not accept your complaint',
  question_asked: 'We have a question for you',
  technician_assigned: 'A technician was assigned',
  work_started: 'The work has started',
  work_finished: 'The work is finished. Is it fixed?',
  question_reminder: 'We are still waiting for your answer',
  confirmation_reminder: 'Is it fixed? Please tell us',
  complaint_closed: 'Your complaint was closed automatically',
  complaint_cancelled: 'We cancelled your complaint',
  cancellation_refused: 'We refused your request to cancel',
  reopening_refused: 'We did not open your complaint again',

  job_assigned: 'You have a new job',
  job_cancelled: 'Your job was cancelled',
  job_taken_away: 'This job is no longer yours',
  report_returned: 'Your report came back to you',
  report_incomplete: 'Something is missing in your report',

  complaint_reported: 'New complaint',
  technician_needed: 'Choose a technician',
  report_submitted: 'Check a report',
  cancellation_requested: 'A customer wants to cancel',
  complaint_reopened: 'A customer opened a complaint again',
  job_blocked: 'A technician cannot go on',
  complaint_completed: 'A complaint is completed',
}

export const PAGE_TITLE = 'Notifications'

/** Only a screen reader hears it, after the number. */
export const UNREAD = 'unread'

/** The bell has only little room. */
export const shortNumber = (unread: number) => (unread > 99 ? '99+' : String(unread))
