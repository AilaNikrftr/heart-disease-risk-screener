// Fastify gateway (backend-for-frontend) in front of the FastAPI model service.
// It validates input, rate-limits screenings, tags every request with an id that
// is passed upstream, writes an audit row per API call, and caches FHIR exports.
// With a Redis client, the rate-limit counters and the cache live in Redis so
// every gateway replica shares them.

import { randomUUID } from 'node:crypto'
import Fastify, { type FastifyError, type FastifyInstance, type FastifyReply } from 'fastify'
import rateLimit from '@fastify/rate-limit'
import type { Redis } from 'ioredis'
import { type AuditStore, MemoryAuditStore } from './audit.js'
import { type ResponseCache, MemoryResponseCache, RedisResponseCache } from './cache.js'
import {
  type ScreeningInput,
  crossFieldErrors,
  listQuery,
  screeningIdParams,
  screeningInputSchema,
} from './schemas.js'
import { UpstreamError, type UpstreamResponse, forward } from './upstream.js'

export interface GatewayOptions {
  upstreamUrl: string
  audit?: AuditStore
  upstreamTimeoutMs?: number
  /** Screenings allowed per client IP per minute. */
  screeningsPerMinute?: number
  logger?: boolean
  /**
   * Trust X-Forwarded-For from a proxy in front (nginx). Without it every
   * client behind the proxy shares nginx's IP and therefore one rate-limit bucket.
   */
  trustProxy?: boolean | string
  /**
   * Shared Redis for rate-limit counters and the response cache. Without it both
   * are kept in this process's memory (fine for one instance, wrong for several).
   */
  redis?: Redis
  /** Overrides the cache backend (tests); defaults to Redis when given, else memory. */
  cache?: ResponseCache
  /** How long a cached FHIR export is kept, in seconds. */
  fhirCacheTtlSeconds?: number
}

const REQUEST_ID = /^[A-Za-z0-9._-]{1,64}$/

export async function buildApp(opts: GatewayOptions): Promise<FastifyInstance> {
  const audit = opts.audit ?? new MemoryAuditStore()
  const timeoutMs = opts.upstreamTimeoutMs ?? 5_000
  const cache = opts.cache ?? (opts.redis ? new RedisResponseCache(opts.redis) : new MemoryResponseCache())
  const fhirTtl = opts.fhirCacheTtlSeconds ?? 300

  const app = Fastify({
    logger: opts.logger ?? false,
    trustProxy: opts.trustProxy ?? false,
    // Reuse the caller's id when it's well formed so one id follows a request
    // from the browser through nginx, this gateway and FastAPI.
    genReqId: (req) => {
      const incoming = req.headers['x-request-id']
      return typeof incoming === 'string' && REQUEST_ID.test(incoming) ? incoming : randomUUID()
    },
    // Fastify strips unknown properties by default; the backend forbids them
    // (extra="forbid"), so reject them here too instead of silently dropping.
    ajv: { customOptions: { allErrors: true, removeAdditional: false } },
  })

  app.addHook('onSend', async (request, reply) => {
    reply.header('x-request-id', request.id)
  })

  // Answer schema errors in FastAPI's shape ({detail: [{loc, msg, type}]}, 422)
  // so the React client's existing error formatting keeps working unchanged.
  app.setErrorHandler((error: FastifyError, request, reply) => {
    if (error.validation) {
      const where = error.validationContext ?? 'body'
      const detail = error.validation.map((v) => {
        const missing = (v.params as { missingProperty?: string }).missingProperty
        const path = v.instancePath.split('/').filter(Boolean)
        if (missing) path.push(missing)
        return { loc: [where, ...path], msg: v.message ?? 'Invalid value', type: v.keyword }
      })
      return reply.code(422).send({ detail })
    }
    if (error.statusCode === 429) return reply.code(429).send({ detail: error.message })
    request.log.error(error)
    return reply.code(500).send({ detail: 'Internal gateway error' })
  })

  await app.register(rateLimit, {
    global: false,
    ...(opts.redis
      ? {
          redis: opts.redis,
          nameSpace: 'screener:gateway:ratelimit:',
          // If Redis is down, let requests through rather than refuse everyone.
          skipOnError: true,
        }
      : {}),
  })

  // Cache calls fail open: a Redis error is logged and the request goes to the
  // model service as if the entry were missing.
  async function cacheGet(key: string) {
    try {
      return await cache.get(key)
    } catch (err) {
      app.log.warn({ err, key }, 'cache read failed')
      return null
    }
  }
  async function cacheRun(what: string, key: string, op: () => Promise<void>) {
    try {
      await op()
    } catch (err) {
      app.log.warn({ err, key }, `cache ${what} failed`)
    }
  }

  async function relay(
    reply: FastifyReply,
    route: string,
    send: () => Promise<UpstreamResponse>,
    bandOf?: (body: unknown) => string | null,
    onUpstream?: (upstream: UpstreamResponse) => Promise<void>,
  ): Promise<FastifyReply> {
    const started = performance.now()
    const request = reply.request
    let status: number
    let band: string | null = null
    try {
      const upstream = await send()
      status = upstream.status
      if (bandOf && upstream.status < 300) {
        try {
          band = bandOf(JSON.parse(upstream.body))
        } catch {
          band = null
        }
      }
      reply.code(upstream.status)
      if (upstream.contentType) reply.type(upstream.contentType)
      reply.send(upstream.status === 204 ? undefined : upstream.body)
      if (onUpstream) await onUpstream(upstream)
    } catch (err) {
      if (!(err instanceof UpstreamError)) throw err
      status = err.timedOut ? 504 : 502
      request.log.warn({ err: err.message }, 'upstream call failed')
      reply.code(status).send({ detail: `Model service ${err.timedOut ? 'timed out' : 'is unavailable'}` })
    }
    const latencyMs = performance.now() - started
    // The response is already queued, so the audit write doesn't add to the user's
    // latency, and an audit failure must not fail their request: log it and move on.
    await audit
      .record({ requestId: request.id, method: request.method, route, status, latencyMs, band })
      .catch((err: unknown) => request.log.error({ err }, 'audit write failed'))
    return reply
  }

  app.get('/healthz', async () => ({ status: 'ok' }))

  app.get('/readyz', async (request, reply) => {
    const checks: Record<string, string> = {}
    try {
      const upstream = await forward(opts.upstreamUrl, {
        method: 'GET',
        path: '/api/health',
        requestId: request.id,
        timeoutMs,
      })
      checks.model_service = upstream.status === 200 ? 'ok' : `status ${upstream.status}`
    } catch (err) {
      checks.model_service = err instanceof Error ? err.message : 'error'
    }
    try {
      await audit.ping()
      checks.audit_db = 'ok'
    } catch {
      checks.audit_db = 'unreachable'
    }
    const ready = Object.values(checks).every((c) => c === 'ok')
    // The cache is optional (the gateway serves without it), so it's reported
    // but doesn't make the gateway unready.
    let cacheStatus = 'ok'
    try {
      await cache.ping()
    } catch {
      cacheStatus = 'unreachable'
    }
    return reply.code(ready ? 200 : 503).send({ ready, checks, optional: { cache: cacheStatus } })
  })

  app.get('/api/health', (request, reply) =>
    relay(reply, 'GET /api/health', () =>
      forward(opts.upstreamUrl, { method: 'GET', path: '/api/health', requestId: request.id, timeoutMs }),
    ),
  )

  app.post<{ Body: ScreeningInput }>(
    '/api/screenings',
    {
      schema: { body: screeningInputSchema },
      config: {
        rateLimit: { max: opts.screeningsPerMinute ?? 30, timeWindow: '1 minute' },
      },
    },
    async (request, reply) => {
      const problems = crossFieldErrors(request.body)
      if (problems.length > 0) {
        return reply.code(422).send({ detail: problems.map((msg) => ({ loc: ['body'], msg, type: 'value_error' })) })
      }
      return relay(
        reply,
        'POST /api/screenings',
        () =>
          forward(opts.upstreamUrl, {
            method: 'POST',
            path: '/api/screenings',
            requestId: request.id,
            body: request.body,
            timeoutMs,
          }),
        (body) => {
          const band = (body as { band?: unknown }).band
          return typeof band === 'string' ? band : null
        },
      )
    },
  )

  app.get<{ Querystring: { limit: number } }>(
    '/api/screenings',
    { schema: { querystring: listQuery } },
    (request, reply) =>
      relay(reply, 'GET /api/screenings', () =>
        forward(opts.upstreamUrl, {
          method: 'GET',
          path: `/api/screenings?limit=${request.query.limit}`,
          requestId: request.id,
          timeoutMs,
        }),
      ),
  )

  app.get<{ Params: { id: number } }>(
    '/api/screenings/:id/fhir',
    { schema: { params: screeningIdParams } },
    async (request, reply) => {
      const route = 'GET /api/screenings/:id/fhir'
      const key = `fhir:${request.params.id}`
      const started = performance.now()
      const hit = await cacheGet(key)
      if (hit) {
        reply.header('x-cache', 'HIT').code(hit.status)
        if (hit.contentType) reply.type(hit.contentType)
        reply.send(hit.body)
        await audit
          .record({ requestId: request.id, method: 'GET', route, status: hit.status, latencyMs: performance.now() - started, band: null })
          .catch((err: unknown) => request.log.error({ err }, 'audit write failed'))
        return reply
      }
      reply.header('x-cache', 'MISS')
      return relay(
        reply,
        route,
        () =>
          forward(opts.upstreamUrl, {
            method: 'GET',
            path: `/api/screenings/${request.params.id}/fhir`,
            requestId: request.id,
            timeoutMs,
          }),
        undefined,
        async (upstream) => {
          // Only cache real exports; a 404 may become a 200 once the id exists.
          if (upstream.status !== 200) return
          await cacheRun('write', key, () =>
            cache.set(key, { status: 200, contentType: upstream.contentType, body: upstream.body }, fhirTtl),
          )
        },
      )
    },
  )

  app.delete<{ Params: { id: number } }>(
    '/api/screenings/:id',
    { schema: { params: screeningIdParams } },
    (request, reply) =>
      relay(
        reply,
        'DELETE /api/screenings/:id',
        () =>
          forward(opts.upstreamUrl, {
            method: 'DELETE',
            path: `/api/screenings/${request.params.id}`,
            requestId: request.id,
            timeoutMs,
          }),
        undefined,
        async (upstream) => {
          // Gone (or never there): a cached export must not outlive the screening.
          if (upstream.status === 204 || upstream.status === 404) {
            const key = `fhir:${request.params.id}`
            await cacheRun('delete', key, () => cache.delete(key))
          }
        },
      ),
  )

  app.get<{ Querystring: { hours: number } }>(
    '/api/gateway/stats',
    {
      schema: {
        querystring: {
          type: 'object',
          properties: { hours: { type: 'integer', minimum: 1, maximum: 168, default: 24 } },
        },
      },
    },
    (request) => audit.stats(request.query.hours),
  )

  app.addHook('onClose', async () => {
    await audit.close()
    await cache.close()
  })

  return app
}
