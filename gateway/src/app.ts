// Fastify gateway (backend-for-frontend) in front of the FastAPI model service.
// It validates input, rate-limits screenings, tags every request with an id that
// is passed upstream, and writes an audit row per API call.

import { randomUUID } from 'node:crypto'
import Fastify, { type FastifyError, type FastifyInstance, type FastifyReply } from 'fastify'
import rateLimit from '@fastify/rate-limit'
import { type AuditStore, MemoryAuditStore } from './audit.js'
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
}

const REQUEST_ID = /^[A-Za-z0-9._-]{1,64}$/

export async function buildApp(opts: GatewayOptions): Promise<FastifyInstance> {
  const audit = opts.audit ?? new MemoryAuditStore()
  const timeoutMs = opts.upstreamTimeoutMs ?? 5_000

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

  await app.register(rateLimit, { global: false })

  async function relay(
    reply: FastifyReply,
    route: string,
    send: () => Promise<UpstreamResponse>,
    bandOf?: (body: unknown) => string | null,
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
    return reply.code(ready ? 200 : 503).send({ ready, checks })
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
    (request, reply) =>
      relay(reply, 'GET /api/screenings/:id/fhir', () =>
        forward(opts.upstreamUrl, {
          method: 'GET',
          path: `/api/screenings/${request.params.id}/fhir`,
          requestId: request.id,
          timeoutMs,
        }),
      ),
  )

  app.delete<{ Params: { id: number } }>(
    '/api/screenings/:id',
    { schema: { params: screeningIdParams } },
    (request, reply) =>
      relay(reply, 'DELETE /api/screenings/:id', () =>
        forward(opts.upstreamUrl, {
          method: 'DELETE',
          path: `/api/screenings/${request.params.id}`,
          requestId: request.id,
          timeoutMs,
        }),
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

  app.addHook('onClose', () => audit.close())

  return app
}
