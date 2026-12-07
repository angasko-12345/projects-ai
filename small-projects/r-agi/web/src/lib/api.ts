/**
 * One place that talks to the bridge.
 *
 * The token comes from /api/session, which is same-origin only, so a page on
 * another origin cannot read it and cannot drive this app. Every request sends
 * it as a header; the bridge also accepts the HttpOnly session cookie for
 * image loads.
 */

let cachedToken: string | null = null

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

export async function api<T>(
  path: string,
  options: { method?: string; body?: unknown; signal?: AbortSignal } = {}
): Promise<T> {
  const token = await sessionToken()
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
