/** Dates in the time zone of the person's device, always written in the same way. */

const DATE = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
const TIME = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' })

/** 13 Dec 2026 */
export const formatDate = (at: string) => DATE.format(new Date(at))

/** 13 Dec 2026, 14:05 */
export const formatDateTime = (at: string) => `${formatDate(at)}, ${TIME.format(new Date(at))}`
