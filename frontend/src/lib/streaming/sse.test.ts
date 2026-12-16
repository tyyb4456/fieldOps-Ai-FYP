import { SseParser, type SseEvent } from './sse'

const read = (...pieces: string[]): SseEvent[] => {
  const parser = new SseParser()
  return pieces.flatMap((piece) => parser.push(piece))
}

const HELLO = { name: 'text_delta', data: '{"delta":"Hi"}', id: '2' }
const lines = (end: string) =>
  ['event: text_delta', 'data: {"delta":"Hi"}', 'id: 2', '', ''].join(end)

it.each([
  ['LF', '\n'],
  ['CRLF', '\r\n'],
])('reads events with %s', (_name, end) => {
  expect(read(lines(end) + lines(end))).toEqual([HELLO, HELLO])
})

it.each([
  ['LF', '\n'],
  ['CRLF', '\r\n'],
])('reads the same wherever the text with %s is cut', (_name, end) => {
  const text = `: ping${end}${end}${lines(end)}${lines(end)}`
  for (let cut = 0; cut <= text.length; cut++) {
    expect(read(text.slice(0, cut), text.slice(cut)), `cut at ${cut}`).toEqual([HELLO, HELLO])
  }
  expect(read(...text)).toEqual([HELLO, HELLO])
})

it('reads a stream that only has CR', () => {
  // The last one could still become a CRLF, so it waits.
  expect(read(lines('\r'), ': ping\r')).toEqual([HELLO])
})

it('ignores comments, unknown fields, and an event without data', () => {
  expect(read(': ping\n\nretry: 5\nevent: nothing\n\n', lines('\n'))).toEqual([HELLO])
})

it('joins several data lines, and takes away only one space', () => {
  expect(read('data:  a\ndata:b\ndata\n\n')).toEqual([
    { name: 'message', data: ' a\nb\n', id: null },
  ])
})

it('does not give out an event that is not finished', () => {
  expect(read(lines('\n').slice(0, -1))).toEqual([])
})
