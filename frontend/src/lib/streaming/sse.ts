/** Reads the framing of Server-Sent Events. What the events mean is not known here. */

export interface SseEvent {
  name: string
  data: string
  id: string | null
}

const LINE_END = /\r\n|\n|\r/g

/**
 * Takes the text in pieces, cut at any place. An event comes out when its empty line has
 * arrived, so one that was cut off by a broken connection never does.
 */
export class SseParser {
  private rest = ''
  private name = ''
  private data: string[] = []
  private id: string | null = null

  push(text: string): SseEvent[] {
    this.rest += text
    const events: SseEvent[] = []
    let start = 0
    for (const end of this.rest.matchAll(LINE_END)) {
      // Perhaps the first half of a CRLF. The next piece tells.
      if (end[0] === '\r' && end.index === this.rest.length - 1) break
      const event = this.line(this.rest.slice(start, end.index))
      if (event) events.push(event)
      start = end.index + end[0].length
    }
    this.rest = this.rest.slice(start)
    return events
  }

  private line(line: string): SseEvent | null {
    if (line === '') return this.finish()
    const colon = line.indexOf(':')
    // A comment, such as the sign of life.
    if (colon === 0) return null
    const field = colon < 0 ? line : line.slice(0, colon)
    const value = colon < 0 ? '' : line.slice(colon + 1).replace(/^ /, '')
    if (field === 'event') this.name = value
    else if (field === 'data') this.data.push(value)
    else if (field === 'id') this.id = value
    return null
  }

  private finish(): SseEvent | null {
    const { name, data, id } = this
    this.name = ''
    this.data = []
    this.id = null
    return data.length > 0 ? { name: name || 'message', data: data.join('\n'), id } : null
  }
}
