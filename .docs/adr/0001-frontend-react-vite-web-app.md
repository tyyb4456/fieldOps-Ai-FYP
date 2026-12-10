# ADR 0001 — Frontend: responsive React + Vite web app instead of Expo

- **Status:** Accepted
- **Date:** 2026-12-10
- **Deciders:** Project owner
- **Related docs:** Doc 10 §3, §3.1, §5; Doc 01 §1.16 row 3; Doc 12 Phase 0 and Phase 4

## Context

Docs 01 and 10 chose one Expo (React Native) app for all roles, with Expo Web only if validated for admin screens. In practice:

- Admins need dense desktop screens (approval queues, setup lists, the CSV import wizard). Expo Web would have to be validated for exactly the screens that matter most.
- Customers and technicians mainly need chat, lists, forms, and photo upload. A mobile browser covers all of these.
- The project is built by a small team (a final-year project). One web toolchain, instant deploys, and no app-store releases reduce delivery risk.
- The team is more productive with React + Vite + Tailwind + shadcn/ui than with React Native styling and native builds.

## Decision

Build one responsive, mobile-first **React + Vite + TypeScript** single-page app in `frontend/`, with **React Router**, **Tailwind CSS v4**, and **shadcn/ui**. TanStack Query, React Hook Form + Zod, Zustand (limited), and Clerk remain as before. Tests use Vitest + React Testing Library + MSW, and Playwright for E2E. The app becomes an installable PWA when notifications land (Phase 7/11).

No native app in the MVP.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Expo (React Native) for all roles | Native camera, push, background tasks | Admin desktop UX needs Expo Web validation; store releases; NativeWind differs from Tailwind | Higher delivery risk for the admin-heavy MVP |
| Expo for mobile + separate React web admin | Best UX per platform | Two apps, two design systems, double the screens | Too much scope |
| Next.js | SSR, file routing | Server runtime not needed (FastAPI is the backend); more moving parts | SPA is enough; all data is authenticated |
| **React + Vite SPA (chosen)** | One codebase, fast tooling, shadcn/ui accessibility, static hosting | Browser limits: iOS Web Push needs a home-screen install; no reliable background uploads | Accepted; risks below |

## Consequences

- **Positive:** one codebase for phone, tablet, and desktop; static deploys and instant rollback; accessible primitives from Radix; the same Tailwind used everywhere.
- **Negative / risks:**
  - Push notifications on iOS only work for an installed PWA (iOS 16.4+). In-app notifications remain the baseline (Doc 12 §3.3 already allows this).
  - Evidence uploads stop if the tab is closed; the upload manager must show state and retry on return (Doc 10 §12, §13).
  - Tokens must never be stored in `localStorage`; rely on Clerk and a strict Content Security Policy.
- **Revisit when:** technicians need background upload, offline-first work, or reliable iOS push. Then evaluate wrapping the web app with Capacitor before a React Native rewrite.

## Documents updated

See `00_changelog.md`, Revision 2.0.
