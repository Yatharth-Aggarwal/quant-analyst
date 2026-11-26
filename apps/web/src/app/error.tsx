"use client";

export default function ErrorPage({ error, retry }: { error: unknown; retry: () => void }) {
  const digest = error instanceof Error ? (error as Error & { digest?: string }).digest : undefined;
  const message = error instanceof Error ? error.message : undefined;
  return (
    <div className="mx-auto max-w-xl rounded-lg border border-line bg-surface-1 p-6">
      <h1 className="text-lg font-semibold">Couldn&apos;t load this page</h1>
      {message && <p className="mt-2 text-sm text-ink-2">{message}</p>}
      <p className="mt-2 text-xs text-ink-3">
        The dashboard reads everything from the research API (default http://localhost:8001). Check it is running and that QA_API_KEY matches its
        API_KEY.{digest && ` Reference: ${digest}.`}
      </p>
      <button type="button" onClick={() => retry()} className="mt-4 rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-white">
        Try again
      </button>
    </div>
  );
}
