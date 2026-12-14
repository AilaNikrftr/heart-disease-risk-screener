// Response cache for the gateway. A FHIR export of a stored screening never
// changes (the bundle is built from the saved row, timestamped with its
// created_at), so it can be cached until the screening is deleted.
//
// MemoryResponseCache is for tests and single-instance dev runs.
// RedisResponseCache shares the cache between gateway replicas.

import { Redis } from 'ioredis'

export interface CachedResponse {
  status: number
  contentType: string | null
  body: string
}

export interface ResponseCache {
  get(key: string): Promise<CachedResponse | null>
  set(key: string, value: CachedResponse, ttlSeconds: number): Promise<void>
  delete(key: string): Promise<void>
  ping(): Promise<void>
  close(): Promise<void>
}

export class MemoryResponseCache implements ResponseCache {
  private readonly entries = new Map<string, { value: CachedResponse; expiresAt: number }>()

  constructor(private readonly now: () => number = Date.now) {}

  async get(key: string): Promise<CachedResponse | null> {
    const entry = this.entries.get(key)
    if (!entry) return null
    if (entry.expiresAt <= this.now()) {
      this.entries.delete(key)
      return null
    }
    return entry.value
  }

  async set(key: string, value: CachedResponse, ttlSeconds: number): Promise<void> {
    this.entries.set(key, { value, expiresAt: this.now() + ttlSeconds * 1000 })
  }

  async delete(key: string): Promise<void> {
    this.entries.delete(key)
  }

  async ping(): Promise<void> {}

  async close(): Promise<void> {}
}

/**
 * Connects with settings that make Redis failures fast instead of queued:
 * no offline queue and one retry per command, so a Redis outage costs a
 * request a few milliseconds (the gateway then skips the cache) rather than
 * hanging it until Redis comes back.
 */
export async function connectRedis(url: string): Promise<Redis> {
  const client = new Redis(url, {
    lazyConnect: true,
    enableOfflineQueue: false,
    maxRetriesPerRequest: 1,
    connectTimeout: 2_000,
    // Keep reconnecting in the background, at most every 2 s.
    retryStrategy: (attempt) => Math.min(attempt * 200, 2_000),
  })
  // Without a listener ioredis logs every failed reconnect as an unhandled error.
  client.on('error', () => {})
  await client.connect()
  return client
}

export class RedisResponseCache implements ResponseCache {
  constructor(
    private readonly redis: Redis,
    private readonly prefix = 'screener:gateway:cache:',
  ) {}

  async get(key: string): Promise<CachedResponse | null> {
    const raw = await this.redis.get(this.prefix + key)
    if (raw === null) return null
    try {
      return JSON.parse(raw) as CachedResponse
    } catch {
      // A corrupt entry is a miss; drop it so the next response replaces it.
      await this.redis.del(this.prefix + key)
      return null
    }
  }

  async set(key: string, value: CachedResponse, ttlSeconds: number): Promise<void> {
    await this.redis.set(this.prefix + key, JSON.stringify(value), 'EX', ttlSeconds)
  }

  async delete(key: string): Promise<void> {
    await this.redis.del(this.prefix + key)
  }

  async ping(): Promise<void> {
    await this.redis.ping()
  }

  async close(): Promise<void> {
    // The Redis client is shared with the rate limiter; whoever created it closes it.
  }
}
