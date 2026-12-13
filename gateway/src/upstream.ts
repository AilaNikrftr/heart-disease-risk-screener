// Forwards a request to the FastAPI service and hands back status, headers and body.

export interface UpstreamResponse {
  status: number
  contentType: string | null
  body: string
}

export class UpstreamError extends Error {
  constructor(
    message: string,
    readonly timedOut: boolean,
  ) {
    super(message)
  }
}

export interface ForwardOptions {
  method: string
  path: string
  requestId: string
  body?: unknown
  timeoutMs: number
}

export async function forward(baseUrl: string, opts: ForwardOptions): Promise<UpstreamResponse> {
  const headers: Record<string, string> = { 'x-request-id': opts.requestId }
  if (opts.body !== undefined) headers['content-type'] = 'application/json'
  let response: Response
  try {
    response = await fetch(new URL(opts.path, baseUrl), {
      method: opts.method,
      headers,
      body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      signal: AbortSignal.timeout(opts.timeoutMs),
    })
  } catch (err) {
    const timedOut = err instanceof DOMException && err.name === 'TimeoutError'
    throw new UpstreamError(timedOut ? 'upstream timed out' : 'upstream unreachable', timedOut)
  }
  return {
    status: response.status,
    contentType: response.headers.get('content-type'),
    body: await response.text(),
  }
}
