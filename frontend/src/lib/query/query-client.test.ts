import { describe, expect, it } from 'vitest'
import { ApiError, messageOf } from '@/lib/api/errors'
import { waitBefore, worthRetrying } from './query-client'

const busy = new ApiError(503, 'VERY_BUSY', 'Busy.', null, { retry_after_seconds: 7 })
const away = new ApiError(503, 'SERVICE_UNAVAILABLE', 'Away.')

describe('another try', () => {
  it('waits as long as the server says', () => {
    expect(worthRetrying(0, busy)).toBe(true)
    expect(waitBefore(0, busy)).toBe(7_000)
    expect(waitBefore(1, busy)).toBe(7_000)
  })

  it('waits longer each time without such a word', () => {
    expect([waitBefore(0, away), waitBefore(1, away)]).toEqual([1_000, 2_000])
    expect(waitBefore(0, new Error('something else'))).toBe(1_000)
  })

  it('is given up after two', () => {
    expect(worthRetrying(2, busy)).toBe(false)
  })

  it('says that many people are there, and not that something is broken', () => {
    expect(messageOf(busy)).toMatch(/Many people/)
    expect(messageOf(away)).toMatch(/problem on our side/)
  })
})
