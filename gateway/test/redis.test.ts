// Runs against a real Redis when TEST_REDIS_URL is set (CI starts one as a
// service container); skipped otherwise.

import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import type { FastifyInstance } from 'fastify'
import type { Redis } from 'ioredis'
import { buildApp } from '../src/app.js'
import { RedisResponseCache, connectRedis } from '../src/cache.js'
import { type FakeUpstream, startFakeUpstream, validInput } from './helpers.js'

const url = process.env.TEST_REDIS_URL

describe.skipIf(!url)('with a shared Redis', () => {
  let redis: Redis
  let upstream: FakeUpstream
  let replicas: FastifyInstance[]

  // Two gateway instances on one Redis, like two replicas behind a load balancer.
  async function startReplicas(): Promise<[FastifyInstance, FastifyInstance]> {
    const start = () => buildApp({ upstreamUrl: upstream.url, redis, screeningsPerMinute: 3, fhirCacheTtlSeconds: 30 })
    const pair: [FastifyInstance, FastifyInstance] = [await start(), await start()]
    replicas = [...pair]
    return pair
  }

  beforeAll(async () => {
    redis = await connectRedis(url!)
  })

  afterAll(async () => {
    await redis.quit()
  })

  beforeEach(async () => {
    await redis.flushdb()
    upstream = await startFakeUpstream()
  })

  afterEach(async () => {
    for (const app of replicas ?? []) await app.close()
    await upstream.close()
  })

  it('shares one rate-limit budget across replicas', async () => {
    const [a, b] = await startReplicas()
    const statuses: number[] = []
    for (const app of [a, b, a, b]) {
      statuses.push((await app.inject({ method: 'POST', url: '/api/screenings', payload: validInput })).statusCode)
    }
    // Per-process counters would have allowed all four (2 per replica, limit 3).
    expect(statuses).toEqual([201, 201, 201, 429])
    const keys = await redis.keys('screener:gateway:ratelimit:*')
    expect(keys.length).toBeGreaterThan(0)
  })

  it('a FHIR export cached by one replica is a hit on the other', async () => {
    const [a, b] = await startReplicas()
    expect((await a.inject({ method: 'GET', url: '/api/screenings/9/fhir' })).headers['x-cache']).toBe('MISS')
    const fromB = await b.inject({ method: 'GET', url: '/api/screenings/9/fhir' })
    expect(fromB.headers['x-cache']).toBe('HIT')
    expect(fromB.headers['content-type']).toContain('application/fhir+json')
    expect(fromB.json()).toEqual({ resourceType: 'Bundle', id: '9' })
    expect(upstream.calls.filter((c) => c.url.endsWith('/fhir'))).toHaveLength(1)
  })

  it('stores entries with a TTL and removes them on delete through any replica', async () => {
    const [a, b] = await startReplicas()
    await a.inject({ method: 'GET', url: '/api/screenings/9/fhir' })
    const ttl = await redis.ttl('screener:gateway:cache:fhir:9')
    expect(ttl).toBeGreaterThan(0)
    expect(ttl).toBeLessThanOrEqual(30)
    expect((await b.inject({ method: 'DELETE', url: '/api/screenings/9' })).statusCode).toBe(204)
    expect(await redis.exists('screener:gateway:cache:fhir:9')).toBe(0)
    expect((await a.inject({ method: 'GET', url: '/api/screenings/9/fhir' })).headers['x-cache']).toBe('MISS')
  })

  it('treats a corrupt entry as a miss and replaces it', async () => {
    const cache = new RedisResponseCache(redis)
    await redis.set('screener:gateway:cache:fhir:4', '{not json', 'EX', 30)
    expect(await cache.get('fhir:4')).toBeNull()
    expect(await redis.exists('screener:gateway:cache:fhir:4')).toBe(0)
  })

  it('keeps serving when Redis goes away (cache and rate limit fail open)', async () => {
    // A separate client so the shared one stays usable for the other tests.
    const doomed = await connectRedis(url!)
    const app = await buildApp({ upstreamUrl: upstream.url, redis: doomed, screeningsPerMinute: 1 })
    replicas = [app]
    doomed.disconnect()
    const fhir = await app.inject({ method: 'GET', url: '/api/screenings/9/fhir' })
    expect(fhir.statusCode).toBe(200)
    expect(fhir.headers['x-cache']).toBe('MISS')
    // With Redis unreachable the limiter skips counting instead of refusing everyone.
    for (let i = 0; i < 3; i++) {
      expect((await app.inject({ method: 'POST', url: '/api/screenings', payload: validInput })).statusCode).toBe(201)
    }
    const ready = await app.inject({ method: 'GET', url: '/readyz' })
    expect(ready.statusCode).toBe(200)
    expect(ready.json().optional).toEqual({ cache: 'unreachable' })
  })
})
