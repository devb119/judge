import { describe, expect, it } from 'vitest'
import { SseParser } from './sse'

describe('SseParser', () => {
  it('parses unnamed messages with ids and multi-line data', () => {
    const parser = new SseParser()
    const out = parser.feed('id: 7\ndata: {"a":1,\ndata: "b":2}\n\n')
    expect(out).toEqual([
      { type: 'event', event: 'message', data: '{"a":1,\n"b":2}', id: '7' },
    ])
  })

  it('handles frames split across chunks, CRLF and a leading BOM', () => {
    const parser = new SseParser()
    expect(parser.feed('\uFEFFid: 1\r\nda')).toEqual([])
    expect(parser.feed('ta: x\r')).toEqual([])
    const out = parser.feed('\n\r\n')
    expect(out).toEqual([
      { type: 'event', event: 'message', data: 'x', id: '1' },
    ])
  })

  it('reports named events, heartbeat comments and retry', () => {
    const parser = new SseParser()
    const out = parser.feed(
      'retry: 3000\n\n: heartbeat\n\nevent: end\ndata: {"status":"completed"}\n\n',
    )
    expect(out).toContainEqual({ type: 'retry', ms: 3000 })
    expect(out).toContainEqual({ type: 'comment', text: 'heartbeat' })
    expect(out).toContainEqual({
      type: 'event',
      event: 'end',
      data: '{"status":"completed"}',
      id: null,
    })
  })

  it('ignores invalid retry values and events without data', () => {
    const parser = new SseParser()
    expect(parser.feed('retry: soon\n\nevent: noop\n\n')).toEqual([])
  })
})
