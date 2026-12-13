// Audit log of requests that passed through the gateway. It stores who-asked-what
// metadata only (route, status, latency, risk band). The health answers themselves
// stay in the FastAPI service's database and are never copied here.

import mysql from 'mysql2/promise'

export interface AuditEntry {
  requestId: string
  method: string
  route: string
  status: number
  latencyMs: number
  band: string | null
}

export interface AuditStats {
  windowHours: number
  total: number
  byStatusClass: Record<string, number>
  byBand: Record<string, number>
  latencyMs: { p50: number | null; p95: number | null }
}

export interface AuditStore {
  record(entry: AuditEntry): Promise<void>
  stats(windowHours: number): Promise<AuditStats>
  ping(): Promise<void>
  close(): Promise<void>
}

/** Nearest-rank percentile of an ascending list. */
export function percentile(sorted: number[], p: number): number | null {
  if (sorted.length === 0) return null
  const rank = Math.ceil((p / 100) * sorted.length)
  return sorted[Math.min(sorted.length, Math.max(1, rank)) - 1] ?? null
}

function summarize(
  windowHours: number,
  rows: { status: number; latencyMs: number; band: string | null }[],
): AuditStats {
  const byStatusClass: Record<string, number> = {}
  const byBand: Record<string, number> = {}
  for (const row of rows) {
    const cls = `${Math.floor(row.status / 100)}xx`
    byStatusClass[cls] = (byStatusClass[cls] ?? 0) + 1
    if (row.band) byBand[row.band] = (byBand[row.band] ?? 0) + 1
  }
  const latencies = rows.map((r) => r.latencyMs).sort((a, b) => a - b)
  return {
    windowHours,
    total: rows.length,
    byStatusClass,
    byBand,
    latencyMs: { p50: percentile(latencies, 50), p95: percentile(latencies, 95) },
  }
}

/** In-process store for local runs without MySQL, and for unit tests. */
export class MemoryAuditStore implements AuditStore {
  readonly entries: (AuditEntry & { at: number })[] = []

  async record(entry: AuditEntry): Promise<void> {
    // Whole milliseconds, same as the MySQL INT column.
    this.entries.push({ ...entry, latencyMs: Math.round(entry.latencyMs), at: Date.now() })
  }

  async stats(windowHours: number): Promise<AuditStats> {
    const since = Date.now() - windowHours * 3_600_000
    return summarize(
      windowHours,
      this.entries.filter((e) => e.at >= since),
    )
  }

  async ping(): Promise<void> {}
  async close(): Promise<void> {}
}

const CREATE_TABLE = `
CREATE TABLE IF NOT EXISTS gateway_audit (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  request_id VARCHAR(64) NOT NULL,
  method VARCHAR(8) NOT NULL,
  route VARCHAR(128) NOT NULL,
  status SMALLINT UNSIGNED NOT NULL,
  latency_ms INT UNSIGNED NOT NULL,
  band VARCHAR(16) NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  INDEX idx_gateway_audit_created_at (created_at)
)`

// Bounds the stats query so a busy day can't pull an unbounded result set.
const STATS_ROW_LIMIT = 50_000

export class MysqlAuditStore implements AuditStore {
  private constructor(private readonly pool: mysql.Pool) {}

  /** Connects and creates the table if it isn't there yet. */
  static async connect(url: string): Promise<MysqlAuditStore> {
    const pool = mysql.createPool({ uri: url, connectionLimit: 5, timezone: 'Z' })
    await pool.query(CREATE_TABLE)
    return new MysqlAuditStore(pool)
  }

  async record(e: AuditEntry): Promise<void> {
    await this.pool.execute(
      'INSERT INTO gateway_audit (request_id, method, route, status, latency_ms, band) VALUES (?, ?, ?, ?, ?, ?)',
      [e.requestId, e.method, e.route, e.status, Math.round(e.latencyMs), e.band],
    )
  }

  async stats(windowHours: number): Promise<AuditStats> {
    const [rows] = await this.pool.query<mysql.RowDataPacket[]>(
      `SELECT status, latency_ms, band FROM gateway_audit
       WHERE created_at >= NOW(3) - INTERVAL ? HOUR
       ORDER BY created_at DESC LIMIT ${STATS_ROW_LIMIT}`,
      [windowHours],
    )
    return summarize(
      windowHours,
      rows.map((r) => ({ status: Number(r.status), latencyMs: Number(r.latency_ms), band: r.band })),
    )
  }

  async ping(): Promise<void> {
    await this.pool.query('SELECT 1')
  }

  async close(): Promise<void> {
    await this.pool.end()
  }
}
