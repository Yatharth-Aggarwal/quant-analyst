# Quant Analyst: research dashboard (Phase 3)

A Next.js 16 app (App Router, Cache Components, Tailwind 4) that renders on the server. It reads the FastAPI service in `apps/api`.

```bash
npm install
cp .env.example .env.local     # QA_API_URL, QA_API_KEY (server-side only)
npm run dev                    # http://localhost:3000, or: npm run build && npm start
```

- **No financial calculations here.** Pages format and plot what the API returns, and every number carries its model version and as-of date.
- **Data access:** `src/lib/api.ts` is server-only. Pages stream their data inside `<Suspense>`, so every route still gets a static shell without the API.
- **Charts:**
  - `lightweight-charts` for prices.
  - `recharts` for everything else.
  - Colours follow the validated categorical palette in `src/app/globals.css`, with a separate selection for light and dark mode.
  - A colour always follows its entity. Status colours always come with a label.
- **Checks:** `npx tsc --noEmit`, `npx eslint`, `npm run build`.

Before changing framework code, read `AGENTS.md`: this Next.js version differs from older conventions.
