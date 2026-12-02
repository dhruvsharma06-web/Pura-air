# Security checklist

Status is strict. "Done" means the control exists in code and has a test or a rule test. It does not mean an outside review. No penetration test has been done. Nothing is deployed, so there is no HTTPS in use.

Scale: done, partial, not done.

| Area | Status | Evidence | Gap |
|---|---|---|---|
| SECRETS | partial | `.gitignore` (`.env`, `*.pem`, `serviceAccount*.json`, `google-services.json`, `firebase_options.dart`, `*.db`, `ai/data/`); `server/.env.example` has names only; `tools/local/run.py` makes a random token; CI job `secrets` runs gitleaks; device keys and claim codes are stored as salted keyed hashes (`server/pura_server/security.py`) | `server/.env` and `server/.sim_keys.json` exist on disk (git-ignored, local only). The repo is not under git yet, so ignore rules and gitleaks have not been run on real history. Firebase project and keys do not exist yet |
| INPUT | done | Pydantic models in `server/pura_server/models.py`; body cap 16 KB in `middleware.py`; name 1-40 chars, fixed room list; RTDB value ranges in `firebase/database.rules.json` | Ingest range checks are tested, but no fuzzing was run |
| INJECTION | done | SQLite store uses bound parameters (`store/sqlite.py`); no shell calls on user data; Firestore has no query strings. Flutter does not render HTML | Not scanned by a tool such as bandit or semgrep |
| AUTH | partial | Local mode: bearer token of 24+ characters, compared in `auth.py`, loopback bind only unless `ALLOW_LAN`. Firebase mode: ID token with revocation check, anonymous rejected (`auth.py` line about `sign_in_provider`). Device ingest uses a per-device key | One shared dev token in local mode. Firebase mode never run against a real project. Firmware signs in anonymously until `firebase/FIRMWARE_CHANGE.md` is applied, so the new RTDB rules will block current devices until then |
| AUTHORISE | done | Owner/member roles in `services/devices.py`; tests for user A versus user B in `server/tests/test_devices.py`; Firestore and RTDB rules with emulator tests in `firebase/test/` | Firestore tests run only with the emulator (CI does run it). No external review |
| TRANSPORT | not done | App default is `http://10.0.2.2:8000`; `tools/local/run.py` serves `http://127.0.0.1:8000` | No HTTPS deployment. The server sends an HSTS header but is not behind TLS. Android cleartext rules for release were not reviewed. Firebase SDK traffic is TLS by default |
| HEADERS | partial | `middleware.py` sets nosniff, frame deny, no-referrer, no-store, CSP `default-src 'none'`, HSTS, permissions policy, CORP. CORS needs exact origins; `*` is refused (`settings.py`) | Headers are tested at the unit level, not checked behind a real proxy. HSTS is meaningless without TLS |
| ABUSE | partial | `server/pura_server/ratelimit.py`: ingest 120/min/device, other 120/min/user, claim and join 5/min/user, failure limits by IP; 30-day retention (`services/maintenance.py`); 10 push tokens per user | In-process limiter, single worker only, resets on restart. `X-Forwarded-For` trusted only from `TRUSTED_PROXIES`. No load test |
| UPLOADS | done (none exist) | No file upload endpoint in `server/pura_server/routers/`. Body cap 16 KB | None. Review again if photos or firmware upload is added |
| ERRORS | done | `server/pura_server/errors.py` gives a JSON body with a code and message; unknown errors return a generic 500; request id in logs and `X-Request-Id`; `ENABLE_DOCS` is off by default | Not checked that every library error path hides details. Logs are plain files with no alerting |
| DEPENDENCIES | partial | Pinned in `server/requirements.txt`, `firebase/package-lock.json`, `app/pubspec.lock`. Audit on 2026-12-03: `pip-audit -r server/requirements.txt` (throwaway venv, `--no-deps`) found "No known vulnerabilities". `npm audit --omit=dev` in `firebase/` did not finish in two tries (about 100 s each, no network result). `firebase/package.json` has only devDependencies, so `--omit=dev` has nothing to audit | `pip-audit` read the pinned list without resolving transitive packages. The npm audit result is unknown. Flutter packages were not audited. No Dependabot |
| AI | partial | Model files are loaded from a local folder (`MODELS_DIR`) and are LightGBM text files, not pickles. AI time limit `AI_TIMEOUT_S`. Control rules are fixed code, not model output. No LLM, no chat, no prompts from users | Model files are not signed or hashed. Adversarial sensor data (someone spoofing readings) is not handled beyond range checks. Cause and forecast quality limits are in [MODEL_CARD.md](MODEL_CARD.md) |
| DATA | partial | Data minimised: readings, device name, room, push token. 30-day retention. Raw DALTON data is not committed. Logs hash user ids for push | No privacy notice, no user data export or delete-account flow, no encryption key management beyond Firebase defaults. Firestore region not chosen. DALTON is AGPL-3.0 non-commercial research |

## Known blockers before any real use

1. Deploy behind HTTPS.
2. Apply `firebase/FIRMWARE_CHANGE.md` to the firmware, then deploy the RTDB rules.
3. Create the Firebase project and run the app against it.
4. Finish the npm audit with a working network and audit the Flutter packages.
5. Replace the in-process rate limiter if more than one server worker is needed.
