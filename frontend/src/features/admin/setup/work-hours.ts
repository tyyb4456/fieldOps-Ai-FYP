import type { Schemas } from '@/lib/api/client'

type Row = Schemas['WorkHours']

/**
 * One working time as people say it: "Monday, 22:00 to 06:00". An `end` at or before `start` is
 * on the next day. The API wants two rows for that, one until midnight and one from midnight.
 */
export interface Shift {
  weekday: number
  start: string
  end: string
}

const MIDNIGHT = '00:00'
/** The API sends "09:00:00". */
const short = (time: string) => time.slice(0, 5)
const after = (weekday: number) => (weekday % 7) + 1

/** Over midnight, and not just until midnight. */
export const endsNextDay = ({ start, end }: Shift) => end !== MIDNIGHT && end <= start

export function toShifts(rows: Row[]): Shift[] {
  const shifts = rows.map(({ weekday, start_time, end_time }) => ({
    weekday,
    start: short(start_time),
    end: short(end_time),
  }))
  const mornings = new Set<Shift>()
  const joined = shifts.map((shift) => {
    if (shift.end !== MIDNIGHT || shift.start === MIDNIGHT) return shift
    // The part after midnight belongs to the evening before, if both are at most one day.
    const morning = shifts.find(
      (one) =>
        one.weekday === after(shift.weekday) &&
        one.start === MIDNIGHT &&
        one.end !== MIDNIGHT &&
        one.end <= shift.start,
    )
    if (!morning) return shift
    mornings.add(morning)
    return { ...shift, end: morning.end }
  })
  return joined.filter((_, index) => !mornings.has(shifts[index]!))
}

export const toRows = (shifts: Shift[]): Row[] =>
  shifts.flatMap((shift) => {
    const { weekday, start, end } = shift
    if (!endsNextDay(shift)) return [{ weekday, start_time: start, end_time: end }]
    return [
      { weekday, start_time: start, end_time: MIDNIGHT },
      { weekday: after(weekday), start_time: MIDNIGHT, end_time: end },
    ]
  })

export function describeShift(shift: Shift) {
  const { start, end } = shift
  return `${start} – ${end === MIDNIGHT ? '24:00' : end}${endsNextDay(shift) ? ' (next day)' : ''}`
}

export const onDay = (shifts: Shift[], weekday: number) =>
  shifts
    .filter((shift) => shift.weekday === weekday)
    .toSorted((one, other) => one.start.localeCompare(other.start))
