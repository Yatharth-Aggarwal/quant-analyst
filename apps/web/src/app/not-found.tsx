import Link from "next/link";

export default function NotFound() {
  return (
    <div className="mx-auto max-w-xl rounded-lg border border-line bg-surface-1 p-6">
      <h1 className="text-lg font-semibold">Not found</h1>
      <p className="mt-2 text-sm text-ink-2">No stock or sector by that name in the research database.</p>
      <Link href="/rankings" className="link mt-4 inline-block text-sm">
        Search the rankings →
      </Link>
    </div>
  );
}
