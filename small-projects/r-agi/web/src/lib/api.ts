/**
 * One place that talks to the bridge.
 *
 * The token comes from /api/session, which is same-origin only, so a page on
 * another origin cannot read it and cannot drive this app. Every request sends
 * it as a header; the bridge also accepts the HttpOnly session cookie for
 * image loads.
 */

let cachedToken: string | null = null
let recovery: Promise<void> | null = null

export class ApiError extends Error {
  status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = "ApiError"
    this.status = status
  }
}

async function sessionToken(): Promise<string> {
  if (cachedToken) return cachedToken
  const response = await fetch("/api/session", { credentials: "same-origin" })
  if (!response.ok) {
    throw new ApiError(response.status, "The local bridge refused the session request.")
  }
  const payload = (await response.json()) as { token: string }
  cachedToken = payload.token
  return cachedToken
}

/** The bridge makes a new token on every run, so a 401 means ours is from the old one. */
function recoverSession(): Promise<void> {
  cachedToken = null
  recovery ??= (async () => {
    try {
      // The HttpOnly session cookie is stale too, and /api/session needs it:
      // fetching the app shell is what makes the bridge set a fresh cookie.
      await fetch("/", { credentials: "same-origin" })
      await sessionToken()
    } finally {
      recovery = null
    }
  })()
  return recovery
}

async function request<T>(
  path: string,
  options: { method?: string; body?: unknown; signal?: AbortSignal },
  token: string
): Promise<T> {
  const response = await fetch(path, {
    method: options.method ?? "GET",
    credentials: "same-origin",
    signal: options.signal,
    headers: {
      "Content-Type": "application/json",
      "X-R-AGI-Token": token,
    },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  })
  const payload = (await response.json().catch(() => null)) as
    | { error?: string }
    | null
  if (!response.ok) {
    throw new ApiError(
      response.status,
      payload?.error ?? `The bridge answered ${response.status}.`
    )
  }
  return payload as T
}

export async function api<T>(
  path: string,
  options: { method?: string; body?: unknown; signal?: AbortSignal } = {}
): Promise<T> {
  try {
    return await request<T>(path, options, await sessionToken())
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 401) throw error
    // A rejected request never reached the core, so retrying it once is safe.
    await recoverSession()
    return await request<T>(path, options, await sessionToken())
  }
}

export function readFileAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      const result = String(reader.result ?? "")
      const comma = result.indexOf(",")
      resolve(comma >= 0 ? result.slice(comma + 1) : result)
    }
    reader.onerror = () => reject(new Error(`Could not read ${file.name}.`))
    reader.readAsDataURL(file)
  })
}

export function errorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message
  return "Something failed without an explanation. Check the bridge log."
}
