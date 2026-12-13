// A stand-in for the FastAPI service: a tiny Fastify server on a random port
// that records what it was sent and answers like the real API.

import Fastify, { type FastifyInstance } from 'fastify'

export interface FakeUpstream {
  url: string
  calls: { method: string; url: string; headers: Record<string, unknown>; body: unknown }[]
  delayMs: number
  close(): Promise<void>
}

export const validInput = {
  age: 54,
  sex: 'male',
  bmi: 29.1,
  systolic_bp: 142,
  diastolic_bp: 88,
  total_cholesterol: 230,
  hdl_cholesterol: 41,
  current_smoker: true,
  diabetes: false,
}

export async function startFakeUpstream(): Promise<FakeUpstream> {
  const app: FastifyInstance = Fastify()
  const state: FakeUpstream = { url: '', calls: [], delayMs: 0, close: () => app.close() }

  app.addHook('onRequest', async (req) => {
    if (state.delayMs) await new Promise((r) => setTimeout(r, state.delayMs))
  })
  app.addHook('preHandler', async (req) => {
    state.calls.push({ method: req.method, url: req.url, headers: req.headers, body: req.body })
  })

  app.get('/api/health', async () => ({ status: 'ok', model_loaded: true, metrics: null }))
  app.post('/api/screenings', async (req, reply) =>
    reply.code(201).send({
      id: 7,
      created_at: '2026-12-13T05:00:00Z',
      answers: req.body,
      score: 0.31,
      band: 'moderate',
      flagged: false,
      top_factors: [],
      disclaimer: 'Educational screening tool, not a diagnosis.',
    }),
  )
  app.get('/api/screenings', async () => [])
  app.get('/api/screenings/:id/fhir', async (req, reply) => {
    const { id } = req.params as { id: string }
    if (id === '404') return reply.code(404).send({ detail: 'Screening not found' })
    return reply.type('application/fhir+json').send({ resourceType: 'Bundle', id })
  })
  app.delete('/api/screenings/:id', async (_req, reply) => reply.code(204).send())

  state.url = await app.listen({ host: '127.0.0.1', port: 0 })
  return state
}
