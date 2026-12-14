import { describeShift, onDay, toRows, toShifts } from './work-hours'

const row = (weekday: number, start_time: string, end_time: string) => ({
  weekday,
  start_time,
  end_time,
})

it('a night shift is one line for people, and two rows for the API', () => {
  const rows = [row(1, '22:00:00', '00:00:00'), row(2, '00:00:00', '06:00:00')]
  const shifts = toShifts(rows)

  expect(shifts).toEqual([{ weekday: 1, start: '22:00', end: '06:00' }])
  expect(describeShift(shifts[0]!)).toBe('22:00 – 06:00 (next day)')
  expect(toRows(shifts)).toEqual([row(1, '22:00', '00:00'), row(2, '00:00', '06:00')])
})

it('from Sunday evening to Monday morning', () => {
  expect(toShifts([row(1, '00:00', '06:00'), row(7, '22:00', '00:00')])).toEqual([
    { weekday: 7, start: '22:00', end: '06:00' },
  ])
  expect(toRows([{ weekday: 7, start: '22:00', end: '06:00' }])).toEqual([
    row(7, '22:00', '00:00'),
    row(1, '00:00', '06:00'),
  ])
})

it('until midnight, a whole day, and early mornings stay as they are', () => {
  const rows = [
    row(1, '16:00', '00:00'),
    row(3, '00:00', '00:00'),
    row(4, '00:00', '00:00'),
    row(6, '00:00', '05:00'),
  ]
  const shifts = toShifts(rows)

  expect(shifts.map(describeShift)).toEqual([
    '16:00 – 24:00',
    '00:00 – 24:00',
    '00:00 – 24:00',
    '00:00 – 05:00',
  ])
  expect(toRows(shifts)).toEqual(rows)
})

it('a late evening and a long next day are not one shift of more than 24 hours', () => {
  const rows = [row(1, '20:00', '00:00'), row(2, '00:00', '21:00')]
  expect(toShifts(rows)).toHaveLength(2)
})

it('the rows of one day are in order', () => {
  const shifts = [
    { weekday: 1, start: '14:00', end: '18:00' },
    { weekday: 2, start: '09:00', end: '17:00' },
    { weekday: 1, start: '08:00', end: '12:00' },
  ]
  expect(onDay(shifts, 1).map(({ start }) => start)).toEqual(['08:00', '14:00'])
})
