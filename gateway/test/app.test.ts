import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { FastifyInstance } from 'fastify'
import { buildApp } from '../src/app.js'
import { MemoryAuditStore, percentile } from '../src/audit.js'
import { type FakeUpstream, startFakeUpstream, validInput } from './helpers.js'

let upstream: FakeUpstream
let audit: MemoryAuditStore
let app: FastifyInstance

beforeEach(async () => {
  upstream = await startFakeUpstream()
  audit = new MemoryAuditStore()
  app = await buildApp({ upstreamUrl: upstream.url, audit, upstreamTimeoutMs: 300, screeningsPerMinute: 3 })
})

afterEach(async () => {
  await app.close()
  await upstream.close()
})

describe('POST /api/screenings', () => {
  it('forwards a valid screening and returns the model result', async () => {
    const res = await app.inject({ method: 'POST', url: '/api/screenings', payload: validInput })
    expect(res.statusCode).toBe(201)
    expect(res.json()).toMatchObject({ id: 7, band: 'moderate' })
    expect(upstream.calls).toHaveLength(1)
    expect(upstream.calls[0]?.body).toEqual(validInput)
  })

  it('rejects out-of-range values with a FastAPI-style 422 and never calls the model', async () => {
    const res = await app.inject({
      method: 'POST',
      url: '/api/screenings',
      payload: { ...validInput, age: 12, bmi: 250 },
    })
    expect(res.statusCode).toBe(422)
    const fields = res.json().detail.map((d: { loc: string[] }) => d.loc.join('.'))
    expect(fields).toEqual(expect.arrayContaining(['body.age', 'body.bmi']))
    expect(upstream.calls).toHaveLength(0)
  })

  it('reports a missing field by name', async () => {
    const { diabetes: _omit, ...rest } = validInput
    const res = await app.inject({ method: 'POST', url: '/api/screenings', payload: rest })
    expect(res.statusCode).toBe(422)
    expect(res.json().detail[0].loc).toEqual(['body', 'diabetes'])
  })

  it('rejects unknown fields', async () => {
    const res = await app.inject({
      method: 'POST',
      url: '/api/screenings',
      payload: { ...validInput, name: 'Jane' },
    })
    expect(res.statusCode).toBe(422)
  })

  it('applies the cross-field rules the backend has', async () => {
    const res = await app.inject({
      method: 'POST',
      url: '/api/screenings',
      payload: { ...validInput, diastolic_bp: 150, total_cholesterol: 180, hdl_cholesterol: 190 },
    })
    expect(res.statusCode).toBe(422)
    const msgs = res.json().detail.map((d: { msg: string }) => d.msg)
    expect(msgs).toEqual([
      'diastolic blood pressure must be lower than systolic',
      'HDL cholesterol must be lower than total cholesterol',
    ])
    expect(upstream.calls).toHaveLength(0)
  })

  it('rate-limits screenings per client', async () => {
    const codes: number[] = []
    for (let i = 0; i < 4; i++) {
      const res = await app.inject({ method: 'POST', url: '/api/screenings', payload: validInput })
      codes.push(res.statusCode)
    }
    expect(codes).toEqual([201, 201, 201, 429])
    expect(upstream.calls).toHaveLength(3)
  })
})

describe('behind a proxy', () => {
  it('gives each forwarded client its own rate-limit bucket', async () => {
    const proxied = await buildApp({ upstreamUrl: upstream.url, screeningsPerMinute: 1, trustProxy: true })
    const post = (ip: string) =>
      proxied.inject({
        method: 'POST',
        url: '/api/screenings',
        payload: validInput,
        headers: { 'x-forwarded-for': ip },
      })
    try {
      expect((await post('203.0.113.1')).statusCode).toBe(201)
      expect((await post('203.0.113.2')).statusCode).toBe(201)
      expect((await post('203.0.113.1')).statusCode).toBe(429)
    } finally {
      await proxied.close()
    }
  })
})

describe('request ids', () => {
  it('passes a well-formed incoming id upstream and echoes it back', async () => {
    const res = await app.inject({
      method: 'POST',
      url: '/api/screenings',
      payload: validInput,
      headers: { 'x-request-id': 'abc-123' },
    })
    expect(res.headers['x-request-id']).toBe('abc-123')
    expect(upstream.calls[0]?.headers['x-request-id']).toBe('abc-123')
  })

  it('replaces a malformed id with a fresh UUID', async () => {
    const res = await app.inject({ method: 'GET', url: '/healthz', headers: { 'x-request-id': 'bad id\n' } })
    expect(res.headers['x-request-id']).toMatch(/^[0-9a-f-]{36}$/)
  })
})

describe('pass-through routes', () => {
  it('keeps the FHIR content type', async () => {
    const res = await app.inject({ method: 'GET', url: '/api/screenings/5/fhir' })
    expect(res.statusCode).toBe(200)
    expect(res.headers['content-type']).toContain('application/fhir+json')
    expect(res.json()).toEqual({ resourceType: 'Bundle', id: '5' })
  })

  it('passes upstream errors through unchanged', async () => {
    const res = await app.inject({ method: 'GET', url: '/api/screenings/404/fhir' })
    expect(res.statusCode).toBe(404)
    expect(res.json()).toEqual({ detail: 'Screening not found' })
  })

  it('rejects a non-numeric id before calling upstream', async () => {
    const res = await app.inject({ method: 'DELETE', url: '/api/screenings/abc' })
    expect(res.statusCode).toBe(422)
    expect(upstream.calls).toHaveLength(0)
  })

  it('returns 204 with no body for deletes', async () => {
    const res = await app.inject({ method: 'DELETE', url: '/api/screenings/3' })
    expect(res.statusCode).toBe(204)
    expect(res.body).toBe('')
  })

  it('validates and forwards the list limit', async () => {
    expect((await app.inject({ method: 'GET', url: '/api/screenings?limit=500' })).statusCode).toBe(422)
    const ok = await app.inject({ method: 'GET', url: '/api/screenings?limit=5' })
    expect(ok.statusCode).toBe(200)
    expect(upstream.calls.at(-1)?.url).toBe('/api/screenings?limit=5')
  })
})

describe('upstream failures', () => {
  it('returns 504 when the model service is too slow', async () => {
    upstream.delayMs = 1_000
    const res = await app.inject({ method: 'POST', url: '/api/screenings', payload: validInput })
    expect(res.statusCode).toBe(504)
    expect(audit.entries.at(-1)?.status).toBe(504)
  })

  it('returns 502 when the model service is down', async () => {
    await upstream.close()
    const res = await app.inject({ method: 'GET', url: '/api/health' })
    expect(res.statusCode).toBe(502)
    const ready = await app.inject({ method: 'GET', url: '/readyz' })
    expect(ready.statusCode).toBe(503)
    expect(ready.json().ready).toBe(false)
  })

  it('still answers the user when the audit write fails', async () => {
    audit.record = async () => {
      throw new Error('db down')
    }
    const res = await app.inject({ method: 'POST', url: '/api/screenings', payload: validInput })
    expect(res.statusCode).toBe(201)
  })
})

describe('audit and stats', () => {
  it('records metadata and the band, never the health answers', async () => {
    await app.inject({ method: 'POST', url: '/api/screenings', payload: validInput })
    const entry = audit.entries[0]
    expect(entry).toMatchObject({ route: 'POST /api/screenings', status: 201, band: 'moderate' })
    expect(JSON.stringify(entry)).not.toContain('cholesterol')
  })

  it('summarizes status classes, bands and latency', async () => {
    await app.inject({ method: 'POST', url: '/api/screenings', payload: validInput })
    await app.inject({ method: 'GET', url: '/api/screenings/404/fhir' })
    const res = await app.inject({ method: 'GET', url: '/api/gateway/stats?hours=1' })
    const stats = res.json()
    expect(stats.total).toBe(2)
    expect(stats.byStatusClass).toEqual({ '2xx': 1, '4xx': 1 })
    expect(stats.byBand).toEqual({ moderate: 1 })
    expect(stats.latencyMs.p95).toBeGreaterThanOrEqual(0)
  })

  it('reports ready when upstream and the audit store are up', async () => {
    const res = await app.inject({ method: 'GET', url: '/readyz' })
    expect(res.json()).toEqual({
      ready: true,
      checks: { model_service: 'ok', audit_db: 'ok' },
      optional: { cache: 'ok' },
    })
  })
})

describe('percentile', () => {
  it('uses nearest rank', () => {
    expect(percentile([], 95)).toBeNull()
    expect(percentile([5], 50)).toBe(5)
    expect(percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 50)).toBe(5)
    expect(percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 95)).toBe(10)
  })
})
