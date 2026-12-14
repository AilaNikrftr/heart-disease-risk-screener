// FHIR export caching with the in-memory cache: hit/miss, invalidation on
// delete, what is (not) cached, expiry, and failing open when the cache breaks.

import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { FastifyInstance } from 'fastify'
import { buildApp } from '../src/app.js'
import { MemoryAuditStore } from '../src/audit.js'
import { MemoryResponseCache } from '../src/cache.js'
import { type FakeUpstream, startFakeUpstream } from './helpers.js'

let upstream: FakeUpstream
let audit: MemoryAuditStore
let cache: MemoryResponseCache
let clock: number
let app: FastifyInstance

const fhirCalls = () => upstream.calls.filter((c) => c.url.endsWith('/fhir')).length

beforeEach(async () => {
  upstream = await startFakeUpstream()
  audit = new MemoryAuditStore()
  clock = 1_000_000
  cache = new MemoryResponseCache(() => clock)
  app = await buildApp({ upstreamUrl: upstream.url, audit, cache, fhirCacheTtlSeconds: 60 })
})

afterEach(async () => {
  await app.close()
  await upstream.close()
})

describe('FHIR export cache', () => {
  it('serves the second request from the cache with the same body and content type', async () => {
    const first = await app.inject({ method: 'GET', url: '/api/screenings/5/fhir' })
    const second = await app.inject({ method: 'GET', url: '/api/screenings/5/fhir' })
    expect(first.headers['x-cache']).toBe('MISS')
    expect(second.headers['x-cache']).toBe('HIT')
    expect(second.statusCode).toBe(200)
    expect(second.headers['content-type']).toContain('application/fhir+json')
    expect(second.body).toBe(first.body)
    expect(fhirCalls()).toBe(1)
  })

  it('keeps one entry per screening', async () => {
    await app.inject({ method: 'GET', url: '/api/screenings/5/fhir' })
    const other = await app.inject({ method: 'GET', url: '/api/screenings/6/fhir' })
    expect(other.headers['x-cache']).toBe('MISS')
    expect(other.json()).toEqual({ resourceType: 'Bundle', id: '6' })
  })

  it('does not cache errors', async () => {
    await app.inject({ method: 'GET', url: '/api/screenings/404/fhir' })
    const again = await app.inject({ method: 'GET', url: '/api/screenings/404/fhir' })
    expect(again.headers['x-cache']).toBe('MISS')
    expect(again.statusCode).toBe(404)
    expect(fhirCalls()).toBe(2)
  })

  it('drops the cached export when the screening is deleted', async () => {
    await app.inject({ method: 'GET', url: '/api/screenings/5/fhir' })
    expect((await app.inject({ method: 'DELETE', url: '/api/screenings/5' })).statusCode).toBe(204)
    const after = await app.inject({ method: 'GET', url: '/api/screenings/5/fhir' })
    expect(after.headers['x-cache']).toBe('MISS')
    expect(fhirCalls()).toBe(2)
  })

  it('expires entries after the TTL', async () => {
    await app.inject({ method: 'GET', url: '/api/screenings/5/fhir' })
    clock += 59_000
    expect((await app.inject({ method: 'GET', url: '/api/screenings/5/fhir' })).headers['x-cache']).toBe('HIT')
    clock += 2_000
    expect((await app.inject({ method: 'GET', url: '/api/screenings/5/fhir' })).headers['x-cache']).toBe('MISS')
  })

  it('audits cache hits like any other call', async () => {
    await app.inject({ method: 'GET', url: '/api/screenings/5/fhir' })
    await app.inject({ method: 'GET', url: '/api/screenings/5/fhir' })
    expect(audit.entries.map((e) => [e.route, e.status])).toEqual([
      ['GET /api/screenings/:id/fhir', 200],
      ['GET /api/screenings/:id/fhir', 200],
    ])
  })

  it('fails open: a broken cache still answers from the model service', async () => {
    const broken = new Error('cache down')
    cache.get = async () => {
      throw broken
    }
    cache.set = async () => {
      throw broken
    }
    cache.ping = async () => {
      throw broken
    }
    const res = await app.inject({ method: 'GET', url: '/api/screenings/5/fhir' })
    expect(res.statusCode).toBe(200)
    expect(res.json()).toEqual({ resourceType: 'Bundle', id: '5' })
    const ready = await app.inject({ method: 'GET', url: '/readyz' })
    expect(ready.statusCode).toBe(200)
    expect(ready.json().optional).toEqual({ cache: 'unreachable' })
  })
})
