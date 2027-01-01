/** All traffic to the server. The access token lives in memory only, never in storage. */
import { words } from "./format";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: unknown = null,
    readonly reference: string | null = null,
  ) {
    super(message);
  }
}

/** A problem whose text is meant for the person using the app. */
export class UserError extends Error {}

export function message(error: unknown): string {
  if (error instanceof UserError) return error.message;
  if (!(error instanceof ApiError)) return "Something went wrong. Reload the page and try again.";
  const list = error.code === "validation" && Array.isArray(error.details) ? error.details : [];
  const first = list[0] as { field: string; message: string } | undefined;
  if (first) return `${words(first.field.split(".").pop() ?? "")}: ${first.message.replace(/^Value error, /, "")}`;
  return error.status >= 500 && error.reference ? `${error.message} Reference: ${error.reference}` : error.message;
}

let access: string | null = null;
let refreshing: Promise<boolean> | null = null;
let onSignedOut: () => void = () => {};

export const setAccess = (token: string | null) => void (access = token);
export const whenSignedOut = (fn: () => void) => void (onSignedOut = fn);

/** Rotate the session. Requests share one refresh, because each refresh token works only once. */
export function refresh(): Promise<boolean> {
  refreshing ??= (async () => {
    try {
      // The lock covers other tabs of this browser, which share the cookie.
      return await navigator.locks.request("signet-refresh", async () => {
        const got = await fetch("/api/v1/auth/refresh", {
          method: "POST",
          headers: { "X-Requested-With": "signet" },
        });
        if (got.ok) access = ((await got.json()) as { access_token: string }).access_token;
        else if (got.status === 401) access = null;
        else throw await failure(got);
        return got.ok;
      });
    } finally {
      refreshing = null;
    }
  })();
  return refreshing;
}

async function failure(got: Response): Promise<ApiError> {
  try {
    const { error } = await got.json();
    return new ApiError(got.status, error.code, error.message, error.details, error.correlation_id);
  } catch {
    return new ApiError(got.status, "http", "The server did not answer as expected. Try again.");
  }
}

export type Auth = string | null; // "Signer …" for people who opened a personal link

/** Send a request and return the raw response. Throws ApiError unless it succeeded. */
export async function send(path: string, init: RequestInit = {}, auth: Auth = null): Promise<Response> {
  const go = () => {
    const headers = new Headers(init.headers);
    if (auth) headers.set("Authorization", auth);
    else if (access) headers.set("Authorization", `Bearer ${access}`);
    return fetch(`/api/v1${path}`, { ...init, headers });
  };
  let got: Response;
  try {
    got = await go();
    if (got.status === 401 && !auth && !path.startsWith("/auth/")) {
      if (await refresh()) got = await go();
      else onSignedOut();
    }
  } catch (e) {
    if (e instanceof ApiError || (e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "network", "Signet cannot be reached. Check your connection.");
  }
  if (!got.ok) throw await failure(got);
  return got;
}

async function call<T>(method: string, path: string, body?: unknown, auth: Auth = null, extra = {}) {
  const form = body instanceof FormData;
  const got = await send(
    path,
    {
      method,
      headers: { ...(body !== undefined && !form ? { "Content-Type": "application/json" } : {}), ...extra },
      body: body === undefined ? undefined : form ? body : JSON.stringify(body),
    },
    auth,
  );
  return (got.status === 204 ? undefined : await got.json()) as T;
}

export const api = {
  get: <T>(path: string, auth?: Auth) => call<T>("GET", path, undefined, auth),
  post: <T>(path: string, body?: unknown, auth?: Auth) => call<T>("POST", path, body ?? {}, auth),
  /** A repeat of the same click or a retry after a lost answer has no second effect. */
  once: <T>(path: string, key: string, body?: unknown) =>
    call<T>("POST", path, body ?? {}, null, { "Idempotency-Key": key }),
  put: <T>(path: string, body?: unknown) => call<T>("PUT", path, body),
  patch: <T>(path: string, body: unknown) => call<T>("PATCH", path, body),
  del: (path: string) => call<void>("DELETE", path),
};

export function query(params: Record<string, unknown>): string {
  const out = new URLSearchParams();
  for (const [k, v] of Object.entries(params))
    for (const item of Array.isArray(v) ? v : [v])
      if (item !== undefined && item !== null && item !== "") out.append(k, String(item));
  const text = out.toString();
  return text && `?${text}`;
}

/** Download through the API, because a plain link cannot carry the access token. */
export async function download(path: string, auth: Auth = null): Promise<void> {
  const got = await send(path, {}, auth);
  const name = /filename\*=UTF-8''([^;]+)|filename="([^"]+)"/.exec(
    got.headers.get("Content-Disposition") ?? "",
  );
  const url = URL.createObjectURL(await got.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name ? decodeURIComponent(name[1] ?? name[2]!) : "download";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}
