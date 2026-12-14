import { type AuditStore, MemoryAuditStore, MysqlAuditStore } from './audit.js'
import { buildApp } from './app.js'
import { connectRedis } from './cache.js'

const upstreamUrl = process.env.UPSTREAM_URL ?? 'http://localhost:8000'
const port = Number(process.env.PORT ?? 3000)
const auditDbUrl = process.env.AUDIT_DB_URL
const redisUrl = process.env.REDIS_URL

const audit: AuditStore = auditDbUrl ? await MysqlAuditStore.connect(auditDbUrl) : new MemoryAuditStore()
const redis = redisUrl ? await connectRedis(redisUrl) : undefined
const app = await buildApp({
  upstreamUrl,
  audit,
  redis,
  fhirCacheTtlSeconds: Number(process.env.FHIR_CACHE_TTL_SECONDS ?? 300),
  screeningsPerMinute: Number(process.env.SCREENINGS_PER_MINUTE ?? 30),
  logger: true,
  // 'true' trusts any proxy; or give the proxy's address/CIDR, e.g. '172.16.0.0/12'.
  trustProxy: process.env.TRUST_PROXY === 'true' ? true : (process.env.TRUST_PROXY || false),
})
app.log.info(
  { upstreamUrl, audit: auditDbUrl ? 'mysql' : 'memory', cache: redis ? 'redis' : 'memory' },
  'gateway starting',
)
if (redis) app.addHook('onClose', async () => void (await redis.quit()))

// Stop taking new connections and let in-flight requests finish on SIGTERM
// (what `docker compose down` and Kubernetes send).
for (const signal of ['SIGTERM', 'SIGINT'] as const) {
  process.once(signal, () => {
    app.log.info({ signal }, 'shutting down')
    void app.close().then(() => process.exit(0))
  })
}

await app.listen({ host: '0.0.0.0', port })
