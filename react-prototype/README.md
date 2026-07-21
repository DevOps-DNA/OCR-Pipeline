# DN Associates — Validation Command Center (React + WebGL frontend)

Production-shaped React 18 + TypeScript + R3F frontend for the `prod/` OCR pipeline.
Brutalist "medical command center" UI: full-bleed volumetric document scanner +
a particle validation core that base-pairs on Correct and shatters on Wrong.

> **Verification honesty:** the **backend endpoints are verified** (Python, tested).
> The **React/TSX is NOT built or run here** — there is no Node toolchain in this
> repo. It is strictly typed and production-structured, but "it compiles / hits 60fps"
> is something you confirm by running `npm install && npm run build` on a Node machine.

## Project structure

```
react-prototype/
├─ package.json            deps + scripts (the "requirements")
├─ vite.config.ts          dev proxy → Python server on :8000
├─ tsconfig.json / .node   strict TS
├─ tailwind / postcss      strict palette (black/dark-gray/white/blue)
├─ index.html
└─ src/
   ├─ main.tsx             entry
   ├─ index.css            tailwind + reduced-motion
   ├─ types.ts             DocType, ReviewStatus, DocumentData, Verdict
   ├─ api.ts               fetchDocs / refreshValidation (typed)
   ├─ App.tsx              layout, fetch, navigation, state machine, export
   └─ three/
      ├─ DocumentScanner.tsx   plane(128²) + displacement, cursor light
      └─ ParticleCore.tsx      4000 THREE.Points, idle/match/error physics
```

## Run

```bash
# in another terminal, the backend must be up:
py -3.11 -m prod.server          # serves :8000 (data + images)

cd react-prototype
npm install
npm run dev                      # http://localhost:5173  (proxies /api,/img → :8000)
# build for prod:  npm run build  → dist/   (serve behind the same /api,/img routes)
```

## Backend it talks to (all VERIFIED on `prod/server.py`)

| Need | Endpoint | Returns |
|---|---|---|
| document list | `GET /api/docs/<type>` | `{type,total,docs:DocumentData[]}` |
| re-validate vs sheet | `GET /api/validate/<type>` | `{rows:{file:"YES"\|"NO"\|""},on,off,none}` |
| document image | `GET /img/<type>/<file>` | JPEG (rendered on demand) |

The frontend never holds its own copy of the data — single source of truth is the
pipeline's `prod_results_<type>.csv` + the master-sheet lookup.

## What it does (prod features, beyond the spec's single mock)

- Real **POD/PI/PO tabs**, fetches the full deck, navigates all docs (`← →`, Next/Prev).
- **State machine** drives the particle core: Correct → `MATCH` (helix, blue) →
  auto-advance; Wrong → `ERROR` (shatter, white) → inline re-key; no-number → re-key only.
- **Refresh** (re-runs the DB lookup live) and **Export** (verdicts CSV).
- Loading / API-error / empty states.
- **Perf gating:** `frameloop="never"` when the tab is hidden; all motion off under
  `prefers-reduced-motion`; `useFrame` mutates preallocated buffers (no per-frame GC).

## Two design flags (unchanged, still true)

1. **`displacementScale` warps the scanned text** — distorts the glyphs a reviewer
   verifies. `F` toggles flat/relief; default it to `0` for accurate reading. The
   particle core has no such issue (margin decoration, signals state, fights nothing).
2. **WebGL cost** — 4000-point physics + a displaced 128² mesh, all day, on whatever
   machines 200 reviewers use. Profile on the target hardware before committing.

## Constraint checklist (from the spec)

- [x] No rounded corners — `rounded-none` default; no radius anywhere
- [x] Only Black / `#0A0A0A` / White / `#2563EB`
- [x] `useFrame` optimized — preallocated buffers, in-place mutation, no allocations
- [x] Full-viewport CSS grid, 65vw / 35vw, 1px white/20 borders
- [x] Strict types; no fields outside the data contract
- [x] Exact scanner + particle-core configs
