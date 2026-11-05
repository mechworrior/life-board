# 0001. TypeScript pinned to 6.0.x

- Status: accepted
- Date: 2026-11-03
- Enforced by: `web/shell/src/architecture.test.ts`
- Source: `CLAUDE.md` at f622ae8 (Stack); `docs/ROADMAP.md`; commits `8f75ea5`, `8934d43`; the test itself.

## Context
- `openapi-typescript` 7.13 generates `web/api-client/src/schema.d.ts` by calling the TypeScript API.
- TypeScript 7.x breaks that call, so the generated client would stop building.
- The pin is `6.0.3` in `web/shell`, `web/api-client` and `web/e2e` (first added in `8f75ea5`; stated in `docs/ROADMAP.md` since `8934d43`).

## Decision
- Every `package.json` under `web/` pins `typescript` to `6.0.x`.
- `web/shell/src/architecture.test.ts` fails when any workspace package declares another major or minor.
- The pin stays while `openapi-typescript` does not support TS 7 (`CLAUDE.md`, Stack).

## Rejected
- Moving to TS 7 now: breaks client generation.

## Consequences
- Automated bumps of `typescript` fail CI until the generator supports it.
- TS 7 features are unavailable until then.
