# Stack research: web UI in TypeScript

- **Concern**: C-? (web UI approach; drivers: the dashboard is the main way of working, phone use, security, maintenance; the concern list of OR-120 is not written yet)
- **Issue**: OR-123
- **Date**: 2026-12-18
- **Question**: How is the dashboard moved to TypeScript: which framework and build setup, and how do old and new pages run side by side until the move is done?
- **Time-box**: 1 day (2026-12-18 to 2026-12-19)
- **Status**: open
- **Sources**: npm registry for every package below, read 2026-12-18 through `scripts/verify-package`; <https://github.com/s-kroonen/dev-standard> (`stacks/README.md`, `stacks/node/project.config`, `copier.yml`, read 2026-12-18 at b3ca064); this repository at `dev` 5fbf9fb (`src/orchestrator/web/`, `docs/design/README.md`, `specs/006-control-surfaces/spec.md`), read 2026-12-18
- **Verified**: `scripts/verify-package npm`, 2026-12-18 — typescript 7.1.2 (Apache-2.0, released 2026-12-17, 7 maintainers); vite 8.4.4 (MIT, 2026-12-15, 3); react 19.3.1 and react-dom 19.3.1 (MIT, 2026-10-14, 2); vue 3.5.48 (MIT, 2026-12-18, 2); svelte 5.61.1 (MIT, 2026-12-15, 3); @sveltejs/kit 3.5.3 (MIT, 2026-12-14, 3); solid-js 2.0.5 (MIT, 2026-12-06, 1); preact 11.3.0 (MIT, 2026-12-05, 6); lit 3.3.3 (BSD-3-Clause, 2026-05-14, 8); htmx.org 2.0.11 (0BSD, 2026-09-22, 1); alpinejs 3.17.6 (MIT, 2026-12-01, 1); astro 7.5.2 (MIT, 2026-12-15, 2); openapi-typescript 7.13.0 (MIT, 2026-02-11, 2); openapi-fetch 0.17.0 (MIT, 2026-02-11, 3); vitest 5.1.2 (MIT, 2026-11-25, 5); @playwright/test 1.66.1 (Apache-2.0, 2026-12-17, 5); eslint 10.17.0 (MIT, 2026-12-11, 2); prettier 3.10.3 (MIT, 2026-12-14, 11)
- **Re-check by**: 2027-03-18

## Question

**Where this stands:** the weights are agreed and the options scored (2026-12-19). React leads;
the owner answered the three open questions on 2026-12-23 (below). The spike (OR-125) measures
bundle size and fit before the decision.

The owner decided (2026-12-15) that the frontend moves to TypeScript, page by page (OR-127). The
backend language is a separate question (OR-122). This note compares how to build the TypeScript
UI, what it needs from the backend and the standard, and how the move runs without a big switch.

## Previous version (remakes)

The prototype's dashboard, read on 2026-12-18:

- 25 Jinja templates and 31 plain script files (about 9,600 lines of JavaScript) plus one
  stylesheet (`app.css`, 1,222 lines). No ES modules, no build step, no types.
- Pages start from data embedded as JSON (`<script type="application/json" id="initial">` in 14
  templates) and then read the API. 7 templates carry inline `<script>` blocks.
- Shared code: `ui.js` (helpers, drawer, confirm, tabs, table, live sections), `objects.js` (the
  drawer and actions of each object), `shell.js` (the header). Live sections refresh from a
  server-sent stream (`/api/events`, spec 006 FR-023).
- No `Content-Security-Policy` header is sent (OR-14 is open).
- What worked: the design rules (`docs/design/README.md`) held across pages: one drawer, one save
  model, live sections, fast first paint. What did not: no types or components, so the same
  shapes are rebuilt by hand per page; no e2e suite (`E2E_CMD` is `none`); the largest page script
  (`service.js`) is 1,181 lines.

## Options

| Option | What it is | Packages (verified 2026-12-18) | Notes |
|---|---|---|---|
| A. Typed plain scripts | Keep the Jinja pages; move the scripts to TypeScript modules built by Vite, no framework | typescript, vite | Smallest step; components stay hand-built |
| B. Server pages + a small library | Keep the Jinja pages; add htmx or Alpine for behaviour | htmx.org, alpinejs | Not TypeScript-first; one maintainer each on npm |
| C. Web components | Lit components mounted inside the existing Jinja pages, page by page | lit, typescript, vite | Standard custom elements; works next to the old scripts |
| D. React | A component framework with Vite, one entry per page or one app | react, react-dom, vite | Largest ecosystem; a runtime in every bundle (size to measure) |
| E. Svelte | A compiled component framework with Vite (or SvelteKit with a static build) | svelte, @sveltejs/kit, vite | Compiles to plain JavaScript; smaller ecosystem than React |
| F. Vue | A component framework with Vite | vue, vite | Middle ground; templates close to HTML |
| G. Solid or Preact | Small React-like frameworks | solid-js, preact | Solid has one npm maintainer |
| H. Astro islands | Static pages with interactive islands | astro | Built for content sites; the dashboard is almost all interactive |

Common to every option: `openapi-typescript` and `openapi-fetch` for a typed API client,
`vitest` for unit and component tests, `@playwright/test` for e2e, `eslint` and `prettier` for the
gates.

## Criteria and weights (agreed with the owner before scoring)

Agreed with the owner on 2026-12-19.

| Key | Criterion | Weight | Source |
|---|---|---|---|
| Fit | Fits the design rules: one drawer, one save model, live sections, fast first paint, the map in SVG | 3 | `docs/design/README.md` |
| Step | Moves page by page, with old and new pages side by side | 3 | OR-127 |
| Type | Type safety end to end, including a client generated from the API | 3 | OR-122, OR-127 |
| Tool | Covered by dev-standard's gates (lint, typecheck, tests, SAST rules, dependency scan, licences) | 2 | standard |
| Size | Bundle size and first paint on a phone over the LAN | 2 | vision: phone use |
| CSP | Works under a strict Content-Security-Policy without `unsafe-inline` | 2 | OR-14, security first |
| Agent | How well AI agents work in it (examples, conventions, error messages) | 2 | one maintainer working with agents |
| Life | Maintenance outlook (maintainers, release cadence, licence) | 2 | standard |

## Scores

1 (poor) to 5 (good) per criterion; the weighted total is out of 95. A score marked `*` rests on an
`ASSUMPTION` or an estimate that the spike (OR-125) measures; Size is an estimate for every option
until then. The toolability problem of one stack profile per project (below) is the same for every
option, so Tool scores only what differs: rule coverage for the framework's templates.

| Option | Fit | Step | Type | Tool | Size | CSP | Agent | Life | Total | Reason |
|---|---|---|---|---|---|---|---|---|---|---|
| D. React | 5 | 4 | 5 | 5 | 3* | 5 | 5 | 5 | **88** | Components and state for drawers and live sections; React rules exist in the open set; the runtime costs bundle size |
| G1. Preact | 4 | 4 | 5 | 4 | 5* | 5 | 4 | 4 | 83 | React's API in a small runtime; fewer ready components |
| E. Svelte | 5 | 4 | 4 | 3* | 5* | 5* | 3 | 4 | 79 | Compiles away; templates need their own checker; Svelte 5 changed its model |
| A. Typed plain scripts | 3 | 5 | 3 | 4 | 5 | 5 | 3 | 5 | 77 | The smallest step; components stay hand-built |
| F. Vue | 5 | 4 | 4 | 3* | 4* | 4* | 4 | 4 | 77 | Close to HTML; strict CSP needs precompiled templates |
| G2. Solid | 4 | 4 | 5 | 3 | 5* | 5 | 3 | 2 | 75 | Fast and small; one maintainer on npm |
| C. Lit | 4 | 5 | 4 | 3* | 4* | 4 | 3 | 3 | 73 | Custom elements drop into the Jinja pages; last release seven months ago |
| H. Astro islands | 2 | 2 | 4 | 3 | 5 | 4 | 3 | 4 | 62 | Built for content sites; brings its own routing and build |
| B. htmx or Alpine | 3* | 5 | 1 | 3 | 5 | 2* | 3 | 2 | 57 | Not TypeScript-first; Alpine's CSP build and one maintainer each |

## Toolability (dev-standard gates)

- dev-standard has a `node` profile (`npm ci`, `prettier`, `eslint` with no warnings, `tsc
  --noEmit`, `npm test`, `npm run build`, opengrep `typescript` and `javascript` rule sets) with
  `scripts/check all` green, and custom SAST rules that raise TypeScript Express coverage on the
  canary from 5/8 to 8/8 — `stacks/README.md`, 2026-12-18 (high).
- **A project has one stack profile.** The Copier question `stack` is a single choice (`none`,
  `python`, `node`, `rust`, `dotnet`, `flutter`) — `copier.yml`, 2026-12-18 (high). This repository
  is `python`. A TypeScript frontend in this repository is therefore not covered by the standard's
  gates as it is. Ways out, each a decision:
  1. the frontend in its own repository with the `node` profile, built and served by the
     orchestrator's image;
  2. dev-standard learns several profiles in one repository (a change to the standard);
  3. the frontend's commands added to this project's `project.config` (a guardrail file: the owner
     changes it), without the node canary and custom rules.
- The node profile excludes two React rules as noise (`react-props-spreading`,
  `jsx-not-internationalized`), so React rules exist in the open rule set; whether rules exist for
  Svelte, Vue or Lit templates is not checked — ASSUMPTION that they are thinner.

## Evidence

- Only 10 of the 172 route decorators in `web/routers/` declare a `response_model` — counted
  2026-12-18 (high). A client generated from today's OpenAPI document would type most answers as
  unknown; a typed client needs response models on the backend first (OR-122 lists the typed API as
  a requirement).
- The OpenAPI document exists and is admin-only (`/api/openapi.json`, spec 006 FR-007) — `web/app.py`,
  2026-12-18 (high).
- The dashboard and the API share one origin and one session cookie, and state-changing requests
  are checked for origin (spec 006 FR-008) — so new pages served by the orchestrator need no CORS and
  no new auth (high).
- Seven templates use inline scripts and fourteen embed JSON in a script tag; a strict CSP needs the
  inline scripts moved to files and the JSON read without `eval` (JSON blocks are allowed as data) —
  templates, 2026-12-18 (high for the count; ASSUMPTION for the exact CSP rules until OR-14).
- solid-js, htmx.org and alpinejs each list one maintainer on npm; preact lists 6, typescript 7,
  lit 8, prettier 11 — registry, 2026-12-18 (high; npm maintainers are publishers, not the whole
  team).
- lit's latest release is 2026-05-14, seven months old; the other frameworks released in the last
  three weeks — registry, 2026-12-18 (high).
- The build runs in CI and the image carries the built files, so the Pi needs no Node.js —
  ASSUMPTION about the image build; the repository already builds an image in CI (`image` check).
- Bundle sizes per framework and first paint on a phone — not measured; for the spike.

## Side by side: how the move runs

Independent of the framework (to confirm in the spike):

1. A Vite project under `frontend/` builds into `src/orchestrator/web/static/app/` with hashed file
   names; the image carries the build, the Pi serves files.
2. A migrated page keeps its route and its Jinja shell (header, session check, the initial JSON),
   and the shell mounts the new page's bundle instead of its old script.
3. The new code reuses the colour and spacing tokens of `app.css`, so old and new pages look the
   same; shared parts (drawer, table, toast, live section) are built once as components.
4. The API client is generated from the OpenAPI document; each page migrates after its endpoints
   have response models.
5. The maintenance page and the sign-in page stay server-rendered: the maintenance page is public
   and must answer when the rest is degraded (spec 005 FR-021).
6. A page is done when its old script is deleted and its e2e test runs in CI.

## Evidence against the leading option

React (D) leads with 88. The strongest case against it:

- A runtime in every page bundle, which costs first paint on a phone; its Size score is the only
  low one and it is an estimate (to measure).
- JSX, hooks and effects add concepts a small dashboard may not need; a mistake in an effect is a
  common source of bugs.
- Its open rules are noisy enough that the standard excludes two of them.
- Preact (83) offers the same API in a smaller runtime; if the spike shows React's size hurts on a
  phone, Preact takes the lead with little code change.

Svelte (79), the third, against it: a smaller ecosystem, fewer examples for agents, a reactivity
model that changed in Svelte 5, and thinner SAST rules for its templates (ASSUMPTION).

## Spike needed?

Yes: OR-125. Build the Services list with one drawer edit and a live section in React, against
the existing API in dry-run mode, inside a Jinja shell. Build the same code once more against
Preact (its React-compatible alias) to measure the size difference without a second codebase.
Measure bundle size, first paint on a phone, build time, and check a strict CSP and one Playwright
test. Add Svelte only if size turns out to decide.

## Recommendation (confidence: medium)

**React with Vite and TypeScript** as one app with client-side routing, with a typed client from
`openapi-typescript` and `openapi-fetch`, `vitest` and `@playwright/test`. Preact is the fallback
if the spike shows React's runtime costs too much on a phone. Confidence is medium: React's lead
over Preact (5 points) rests on Size, which is an estimate.

The owner's answers (2026-12-23) shape the move:

1. **The gates: dev-standard learns several stack profiles in one repository**, so this
   repository runs the `python` and `node` profiles side by side, with the node canary and custom
   rules. The change lands in dev-standard first and reaches this project through
   `scripts/update-standard`; the frontend work starts after it. If OR-122 moves the backend to
   TypeScript, one `node` profile covers the repository and the change is not needed.
2. **One app, not a bundle per page.** The app owns the shell: navigation, the sign-in redirect on
   a 401, the session timeout warning and refresh (OR-119), and the live sections. It moves page by
   page all the same: the app serves the pages that have moved, links to the Jinja pages that have
   not, and the backend answers the app's routes with its entry page. The one shell suits React,
   Preact, Svelte and Vue, which bring routers; it removes the main advantage of typed plain scripts
   (A), Lit (C) and Astro islands (H), which scored on dropping into the Jinja pages. The ranking
   stays as scored.
3. **Response models per page, with its move.** Each page's move adds response models to the
   routes it calls, so the typed client grows with the app; no backend task up front.

## Open questions

1. Where the frontend lives for the gates: this repository, with dev-standard changed to allow
   several stack profiles (owner, 2026-12-23).
2. The shape: one app with client-side routing (owner, 2026-12-23; the proposal was one bundle per
   page).
3. Response models: added per page, with its move (owner, 2026-12-23).
