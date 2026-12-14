/** Dates in the time zone of the person's device, always written in the same way. */

const DATE = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
const TIME = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' })

/** 13 Dec 2026 */
export const formatDate = (at: string) => DATE.format(new Date(at))

/**
 * For a date without a time, such as "2027-03-01". It is the same day everywhere, so the time
 * zone of the device must not move it.
 */
const DAY = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  timeZone: 'UTC',
})
export const formatDay = (day: string) => DAY.format(new Date(day))

/** 13 Dec 2026, 14:05 */
export const formatDateTime = (at: string) => `${formatDate(at)}, ${TIME.format(new Date(at))}`
