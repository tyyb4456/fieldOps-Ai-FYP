import { formatDay } from './format'
import { dayIn, describePeriod, momentIn, nextDay, usableZone } from './time-zone'

describe('momentIn', () => {
  it.each([
    ['Asia/Karachi', '2026-12-14', '09:00', '2026-12-14T04:00:00.000Z'],
    ['Asia/Kolkata', '2026-12-14', '00:00', '2026-12-13T18:30:00.000Z'],
    // Summer and winter.
    ['Europe/Berlin', '2026-07-01', '09:00', '2026-07-01T07:00:00.000Z'],
    ['Europe/Berlin', '2026-12-01', '09:00', '2026-12-01T08:00:00.000Z'],
    // Around the change to summer time in New York, at 02:00 on 8 March 2026.
    ['America/New_York', '2026-03-08', '01:30', '2026-03-08T06:30:00.000Z'],
    ['America/New_York', '2026-03-08', '03:30', '2026-03-08T07:30:00.000Z'],
    ['UTC', '2026-12-14', '23:59', '2026-12-14T23:59:00.000Z'],
  ])('%s %s %s', (zone, day, time, expected) => {
    expect(momentIn(zone, day, time)).toBe(expected)
  })

  it('takes the time after the change, when summer time skips it', () => {
    // 02:30 does not exist there on this day. It becomes 03:30.
    expect(momentIn('America/New_York', '2026-03-08', '02:30')).toBe('2026-03-08T07:30:00.000Z')
    // In Havana, the day itself starts at 01:00.
    expect(momentIn('America/Havana', '2026-03-08')).toBe('2026-03-08T05:00:00.000Z')
  })
})

it('dayIn says which day it is there', () => {
  expect(dayIn('Asia/Karachi', '2026-12-14T20:00:00Z')).toBe('2026-12-15')
  expect(dayIn('America/New_York', '2026-12-15T03:00:00Z')).toBe('2026-12-14')
})

it('nextDay goes over the end of a month and a year', () => {
  expect(nextDay('2026-12-31')).toBe('2027-01-01')
  expect(nextDay('2028-02-28')).toBe('2028-02-29')
})

describe('describePeriod', () => {
  const describeIn = (zone: string, start: string, end: string) =>
    describePeriod(zone, start, end, formatDay)

  it('shows whole days without times', () => {
    expect(describeIn('Asia/Karachi', '2026-12-13T19:00:00Z', '2026-12-14T19:00:00Z')).toBe(
      '14 Dec 2026',
    )
    expect(describeIn('Asia/Karachi', '2026-12-13T19:00:00Z', '2026-12-16T19:00:00Z')).toBe(
      '14 Dec 2026 – 16 Dec 2026',
    )
    expect(describeIn('America/Havana', '2026-03-08T05:00:00Z', '2026-03-09T04:00:00Z')).toBe(
      '8 Mar 2026',
    )
  })

  it('shows the times on the clock there', () => {
    expect(describeIn('Asia/Karachi', '2026-12-14T04:00:00Z', '2026-12-14T07:30:00Z')).toBe(
      '14 Dec 2026, 09:00 – 12:30',
    )
    // The same moments are whole days for somebody else.
    expect(describeIn('UTC', '2026-12-13T19:00:00Z', '2026-12-14T19:00:00Z')).toBe(
      '13 Dec 2026, 19:00 – 14 Dec 2026, 19:00',
    )
  })

  it('comes back from what was typed', () => {
    const zone = 'Europe/Istanbul'
    const start = momentIn(zone, '2027-01-04')
    const end = momentIn(zone, nextDay('2027-01-06'))
    expect(describeIn(zone, start, end)).toBe('4 Jan 2027 – 6 Jan 2027')
  })
})

it('a zone that this browser does not know becomes UTC, and says so', () => {
  expect(usableZone('Asia/Karachi')).toBe('Asia/Karachi')
  expect(usableZone('Not/AZone')).toBe('UTC')
})

it('a date without a time is the same day everywhere', () => {
  expect(formatDay('2027-03-01')).toBe('1 Mar 2027')
})
