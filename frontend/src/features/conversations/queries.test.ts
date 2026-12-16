import { message, questionCard } from '@/test/chat'
import { merge } from './queries'

type Messages = Parameters<typeof merge>[1]

const numbered = (from: number, to: number, status: 'open' | 'answered' = 'open') =>
  Array.from({ length: to - from + 1 }, (_, at) =>
    from + at === 5
      ? message({ message_id: '5', type: 'card', card: questionCard({ status }) })
      : message({ message_id: `${from + at}` }),
  )
/** The newest page first, as they are loaded. */
const pages = (...items: ReturnType<typeof numbered>[]): Messages => ({
  pages: items.map((page) => ({ items: page, next_cursor: null, has_newer: false })),
  pageParams: items.map((_, at) => (at ? String(at) : undefined)),
})
const ids = (data: Messages) =>
  data.pages.toReversed().flatMap(({ items }) => items.map(({ message_id }) => +message_id))
const range = (from: number, to: number) =>
  Array.from({ length: to - from + 1 }, (_, at) => from + at)

describe('messages that are loaded again', () => {
  it('keep what was added in the meantime', () => {
    const merged = merge(pages(numbered(4, 9)), pages(numbered(4, 7, 'answered')))

    expect(ids(merged)).toEqual(range(4, 9))
    expect(merged.pages[0]!.items[1]!.card).toMatchObject({ request: { status: 'answered' } })
  })

  it('keep the earlier ones that did not come again', () => {
    const merged = merge(
      pages(numbered(6, 12), numbered(1, 5)),
      pages(numbered(8, 13), numbered(5, 7, 'answered')),
    )

    expect(ids(merged)).toEqual(range(1, 13))
    const five = merged.pages.flatMap(({ items }) => items).find((one) => one.message_id === '5')
    expect(five!.card).toMatchObject({ request: { status: 'answered' } })
  })

  it('take an earlier page, and stay the same when nothing is new', () => {
    const before = pages(numbered(6, 9))
    expect(ids(merge(before, pages(numbered(6, 9), numbered(1, 5))))).toEqual(range(1, 9))
    expect(merge(before, pages(numbered(6, 9)))).toBe(before)
    expect(merge(undefined, before)).toBe(before)
    expect(ids(merge(pages([]), before))).toEqual(range(6, 9))
  })
})
