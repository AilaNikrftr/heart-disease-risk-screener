import { type AuditStore, MemoryAuditStore, MysqlAuditStore } from './audit.js'
import { buildApp } from './app.js'

const upstreamUrl = process.env.UPSTREAM_URL ?? 'http://localhost:8000'
const port = Number(process.env.PORT ?? 3000)
const auditDbUrl = process.env.AUDIT_DB_URL

const audit: AuditStore = auditDbUrl ? await MysqlAuditStore.connect(auditDbUrl) : new MemoryAuditStore()
const app = await buildApp({
  upstreamUrl,
  audit,
  screeningsPerMinute: Number(process.env.SCREENINGS_PER_MINUTE ?? 30),
  logger: true,
})
app.log.info({ upstreamUrl, audit: auditDbUrl ? 'mysql' : 'memory' }, 'gateway starting')

// Stop taking new connections and let in-flight requests finish on SIGTERM
// (what `docker compose down` and Kubernetes send).
for (const signal of ['SIGTERM', 'SIGINT'] as const) {
  process.once(signal, () => {
    app.log.info({ signal }, 'shutting down')
    void app.close().then(() => process.exit(0))
  })
}

await app.listen({ host: '0.0.0.0', port })
