# Pura Air: PROJECT.md

Value: see your room's air, know what is coming and why, and let the purifier react first.
Journey: open app -> see air now -> smoke starts -> app warns early, names likely cause, raises fan.
Place: Mumbai homes. Mode: project (S0-S5, quality first; leftovers move to next day).

## Features
| ID | Feature | P | Acceptance |
|---|---|---|---|
| F1 | Live air (Home) | P0 | New reading shows in app within 5 s |
| F2 | PM2.5 forecast 10/30/60 min with range | P0 | Beats persistence and old linear method on held-out homes |
| F3 | Likely cause | P0 | Reported per-class on held-out homes; abstains when unsure |
| F4 | Auto/manual control | P0 | Device receives new controls in next reply |
| F5 | History 1h/24h/7d | P0 | Real stored data only |
| F6 | Devices: claim, rename, share, remove | P0 | User A can never read user B's device |
| F7 | Login (Firebase email + Google) | P0 | Needs the user's Firebase project |
| F8 | Alerts | P1 | In-app events; push when Firebase ready |
Non-goals: chat assistant, web release.

## Architecture
device/simulator -> FastAPI (server/) + pura_ai (ai/) -> SQLite (local) or Firestore -> Flutter (app/)

## Roles (agents)
Lead Opus 5.5: contract, AI core, design system, key screens, review of everything.
Sonnet: backend, firebase rules, monitor, frontend tests, data. Haiku: small lookups, docs, formatting, checks.

## Rules
No commit/push/deploy without the user's OK. Mocks and simulator data are labelled. No invented numbers.
Licences: DALTON data is AGPL-3.0, non-commercial research. Raw data is never committed.

## Status
Updated 2026-12-03. Details in README.md and docs/SECURITY.md.
- Done: Flutter app (demo, API and Firebase modes), FastAPI server (SQLite and Firestore stores), pura_ai (AQI, forecast, cause, SMART rules), Firestore and RTDB rules with emulator tests, CONTRACT v2.1.
- Simulated: all demo and local-run rooms. Real device data has not been used.
- Not done: real device connected, Firebase project created, push tested on a phone, iOS build, HTTPS deployment.
