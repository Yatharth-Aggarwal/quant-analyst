import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "Quant Analyst", template: "%s · Quant Analyst" },
  description: "Indian equity research dashboard: quant scores, factors, sectors, regime and strategy research.",
};

const NAV = [
  { href: "/", label: "Overview" },
  { href: "/rankings", label: "Rankings" },
  { href: "/sectors", label: "Sectors" },
  { href: "/strategies", label: "Strategies" },
  { href: "/models", label: "Models" },
  { href: "/data", label: "Data & method" },
];

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="min-h-full flex flex-col">
        <header className="border-b border-line bg-surface-1">
          <div className="mx-auto flex max-w-[1400px] flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
            <Link href="/" className="text-[15px] font-semibold tracking-tight">
              Quant Analyst
            </Link>
            <nav className="flex flex-wrap gap-1 text-sm">
              {NAV.map((n) => (
                <Link key={n.href} href={n.href} className="rounded-md px-2.5 py-1.5 text-ink-2 hover:bg-surface-2 hover:text-ink">
                  {n.label}
                </Link>
              ))}
            </nav>
            <form action="/rankings" className="ml-auto">
              <label htmlFor="global-search" className="sr-only">
                Search stocks
              </label>
              <input
                id="global-search"
                name="q"
                placeholder="Search symbol or company"
                className="w-56 rounded-md border border-line bg-surface-0 px-3 py-1.5 text-sm outline-none focus:border-accent"
              />
            </form>
          </div>
        </header>
        <main className="mx-auto w-full max-w-[1400px] flex-1 px-4 py-6">{children}</main>
        <footer className="border-t border-line bg-surface-1">
          <div className="mx-auto max-w-[1400px] px-4 py-4 text-xs text-ink-3">
            Quantitative research and analytics only — not investment advice. Scores come from the deterministic quant
            engine; every figure carries its model version and as-of date.
          </div>
        </footer>
      </body>
    </html>
  );
}
