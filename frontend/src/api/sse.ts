/**
 * Incremental Server-Sent Events parser following the WHATWG event-stream
 * rules. It accepts text in arbitrary chunks (a frame, a line or a CRLF pair
 * may be split anywhere) and reports dispatched messages, comments and retry
 * instructions in order.
 */

export type SseMessage =
  | { type: 'event'; event: string; data: string; id: string | null }
  | { type: 'comment'; text: string }
  | { type: 'retry'; ms: number }

export class SseParser {
  private buffer = ''
  private data: string[] = []
  private eventType = ''
  private lastEventId: string | null = null
  private pendingCR = false
  private started = false

  /** Feed decoded text; returns the messages completed by this chunk. */
  feed(chunk: string): SseMessage[] {
    let text = chunk
    if (!this.started && text.length) {
      this.started = true
      if (text.charCodeAt(0) === 0xfeff) text = text.slice(1)
    }
    if (this.pendingCR && text.startsWith('\n')) text = text.slice(1)
    this.pendingCR = false
    this.buffer += text
    const out: SseMessage[] = []
    let start = 0
    for (let i = 0; i < this.buffer.length; i++) {
      const char = this.buffer[i]
      if (char !== '\n' && char !== '\r') continue
      const line = this.buffer.slice(start, i)
      if (char === '\r') {
        if (i + 1 === this.buffer.length) this.pendingCR = true
        else if (this.buffer[i + 1] === '\n') i++
      }
      start = i + 1
      this.line(line, out)
    }
    this.buffer = this.buffer.slice(start)
    return out
  }

  /** The id carried into the next connection, as the spec defines it. */
  get id(): string | null {
    return this.lastEventId
  }

  private line(line: string, out: SseMessage[]) {
    if (line === '') {
      if (this.data.length) {
        out.push({
          type: 'event',
          event: this.eventType || 'message',
          data: this.data.join('\n'),
          id: this.lastEventId,
        })
      }
      this.data = []
      this.eventType = ''
      return
    }
    if (line.startsWith(':')) {
      out.push({ type: 'comment', text: line.slice(1).trimStart() })
      return
    }
    const colon = line.indexOf(':')
    const field = colon === -1 ? line : line.slice(0, colon)
    let value = colon === -1 ? '' : line.slice(colon + 1)
    if (value.startsWith(' ')) value = value.slice(1)
    switch (field) {
      case 'data':
        this.data.push(value)
        break
      case 'event':
        this.eventType = value
        break
      case 'id':
        if (!value.includes('\u0000')) this.lastEventId = value
        break
      case 'retry':
        if (/^\d+$/.test(value)) out.push({ type: 'retry', ms: Number(value) })
        break
      default:
        break
    }
  }
}
