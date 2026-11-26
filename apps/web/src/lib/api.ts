import "server-only";

/**
 * Server-side client for the FastAPI backend. The API key stays on the server: pages render on
 * the server and only send HTML / serialised props to the browser. The frontend does no
 * financial calculations; it formats and plots what the API returns.
 */

const BASE = process.env.QA_API_URL ?? "http://localhost:8001";
const KEY = process.env.QA_API_KEY ?? "";

export type Meta = {
  as_of: string | null;
  model_version: string | null;
  data_freshness: Record<string, unknown>;
  unavailable_metrics: string[];
  [k: string]: unknown;
};

export type Envelope<T> = { data: T; meta: Meta };

export class ApiError extends Error {
  constructor(
    public status: number,
    public path: string,
    message: string,
  ) {
    super(message);
  }
}

type Params = Record<string, string | number | boolean | null | undefined>;

export async function api<T>(path: string, params?: Params): Promise<Envelope<T>> {
  const url = new URL(`/api/v1${path}`, BASE);
  for (const [k, v] of Object.entries(params ?? {})) {
    if (v !== undefined && v !== null && v !== "") url.searchParams.set(k, String(v));
  }
  let res: Response;
  try {
    res = await fetch(url, { headers: { "X-API-Key": KEY } });
  } catch {
    throw new ApiError(503, path, `The research API is not reachable at ${BASE}. Start it with: uvicorn apps.api.main:app --port 8001`);
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {}
    throw new ApiError(res.status, path, String(detail));
  }
  return res.json() as Promise<Envelope<T>>;
}

/** Like api(), but resolves to null on 404 (e.g. a stock outside the research universe). */
export async function apiOrNull<T>(path: string, params?: Params): Promise<Envelope<T> | null> {
  try {
    return await api<T>(path, params);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return null;
    throw e;
  }
}
