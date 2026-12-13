// Runs against a real MySQL 8 when TEST_MYSQL_URL is set (CI starts one as a
// service container); skipped otherwise.

import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import mysql from 'mysql2/promise'
import { buildApp } from '../src/app.js'
import { MysqlAuditStore } from '../src/audit.js'
import { type FakeUpstream, startFakeUpstream, validInput } from './helpers.js'

const url = process.env.TEST_MYSQL_URL

describe.skipIf(!url)('MysqlAuditStore', () => {
  let store: MysqlAuditStore
  let admin: mysql.Connection

  beforeAll(async () => {
    store = await MysqlAuditStore.connect(url!)
    admin = await mysql.createConnection({ uri: url! })
  })

  afterAll(async () => {
    await store.close()
    await admin.end()
  })

  beforeEach(async () => {
    await admin.query('DELETE FROM gateway_audit')
  })

  it('creates the table idempotently', async () => {
    const again = await MysqlAuditStore.connect(url!)
    await again.close()
    const [rows] = await admin.query<mysql.RowDataPacket[]>("SHOW TABLES LIKE 'gateway_audit'")
    expect(rows).toHaveLength(1)
  })

  it('stores rows and computes stats in SQL time', async () => {
    for (const [status, latency, band] of [
      [201, 10, 'low'],
      [201, 20, 'high'],
      [422, 2, null],
      [502, 40, null],
    ] as const) {
      await store.record({ requestId: `r${latency}`, method: 'POST', route: 'POST /api/screenings', status, latencyMs: latency, band })
    }
    const stats = await store.stats(1)
    expect(stats.total).toBe(4)
    expect(stats.byStatusClass).toEqual({ '2xx': 2, '4xx': 1, '5xx': 1 })
    expect(stats.byBand).toEqual({ low: 1, high: 1 })
    expect(stats.latencyMs).toEqual({ p50: 10, p95: 40 })
  })

  it('leaves rows older than the window out of the stats', async () => {
    await store.record({ requestId: 'old', method: 'GET', route: 'GET /api/health', status: 200, latencyMs: 5, band: null })
    await admin.query("UPDATE gateway_audit SET created_at = NOW(3) - INTERVAL 3 HOUR WHERE request_id = 'old'")
    await store.record({ requestId: 'new', method: 'GET', route: 'GET /api/health', status: 200, latencyMs: 5, band: null })
    expect((await store.stats(1)).total).toBe(1)
    expect((await store.stats(4)).total).toBe(2)
  })

  it('records gateway traffic end to end', async () => {
    const upstream: FakeUpstream = await startFakeUpstream()
    const app = await buildApp({ upstreamUrl: upstream.url, audit: await MysqlAuditStore.connect(url!) })
    try {
      await app.inject({ method: 'POST', url: '/api/screenings', payload: validInput, headers: { 'x-request-id': 'e2e-1' } })
      // The gateway writes the audit row after the response goes out, so poll briefly.
      let rows: mysql.RowDataPacket[] = []
      for (let i = 0; i < 20 && rows.length === 0; i++) {
        ;[rows] = await admin.query<mysql.RowDataPacket[]>(
          "SELECT route, status, band FROM gateway_audit WHERE request_id = 'e2e-1'",
        )
        if (rows.length === 0) await new Promise((r) => setTimeout(r, 50))
      }
      expect(rows).toEqual([{ route: 'POST /api/screenings', status: 201, band: 'moderate' }])
    } finally {
      await app.close()
      await upstream.close()
    }
  })
})
