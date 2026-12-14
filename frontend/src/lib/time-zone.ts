/**
 * Times on the clock of another place. Time off is on the technician's own clock, wherever the
 * device is (Doc 09 §26.3).
 */

/** The browser may not know every zone that the server knows. UTC is still right, and shown. */
export function usableZone(zone: string) {
  try {
    new Intl.DateTimeFormat('en-GB', { timeZone: zone })
    return zone
  } catch {
    return 'UTC'
  }
}

/** What the clock there shows at this moment, written as if it were UTC. */
function clockAt(at: number, zone: string) {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: zone,
    hourCycle: 'h23',
    year: 'numeric',
    month: 'numeric',
    day: 'numeric',
    hour: 'numeric',
    minute: 'numeric',
    second: 'numeric',
  }).formatToParts(at)
  const part = (type: Intl.DateTimeFormatPartTypes) =>
    Number(parts.find((one) => one.type === type)!.value)
  return Date.UTC(
    part('year'),
    part('month') - 1,
    part('day'),
    part('hour'),
    part('minute'),
    part('second'),
  )
}

/** "2026-12-14" and "09:00" there, as an exact moment. */
export function momentIn(zone: string, day: string, time = '00:00') {
  const wanted = Date.parse(`${day}T${time}Z`)
  const before = (guess: number) => wanted - (clockAt(guess, zone) - guess)
  // The first guess can be on the wrong side of a change to or from summer time.
  const first = before(wanted)
  const second = before(first)
  // A time that summer time skips does not exist. Then it is the same time after the change.
  const at = clockAt(second, zone) === wanted ? second : Math.max(first, second)
  return new Date(at).toISOString()
}

/** The date there: "2026-12-14". */
export const dayIn = (zone: string, at: string) =>
  new Date(clockAt(Date.parse(at), zone)).toISOString().slice(0, 10)

/** The time there: "09:00". */
const timeIn = (zone: string, at: string) =>
  new Date(clockAt(Date.parse(at), zone)).toISOString().slice(11, 16)

const startsDay = (zone: string, at: string) =>
  Date.parse(momentIn(zone, dayIn(zone, at))) === Date.parse(at)

/** "2026-12-14" → "2026-12-15" */
export function nextDay(day: string) {
  const next = new Date(day)
  next.setUTCDate(next.getUTCDate() + 1)
  return next.toISOString().slice(0, 10)
}

/** Whole days are shown without times: "14 Dec 2026 – 16 Dec 2026". */
export function describePeriod(
  zone: string,
  start: string,
  end: string,
  formatDay: (day: string) => string,
) {
  const first = dayIn(zone, start)
  if (startsDay(zone, start) && startsDay(zone, end)) {
    const last = dayIn(zone, new Date(Date.parse(end) - 1).toISOString())
    return first === last ? formatDay(first) : `${formatDay(first)} – ${formatDay(last)}`
  }
  const last = dayIn(zone, end)
  const from = `${formatDay(first)}, ${timeIn(zone, start)}`
  return first === last
    ? `${from} – ${timeIn(zone, end)}`
    : `${from} – ${formatDay(last)}, ${timeIn(zone, end)}`
}
