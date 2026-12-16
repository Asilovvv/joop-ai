# Security

What protects a business's data and its customers' data in Joop AI, layer by layer, and where each protection lives
in the code. Every line below names code that exists; none of it is a plan.

## Who may see what

| Protection | Where |
|---|---|
| Passwords are stored as `scrypt` hashes with a random salt (n = 2^14, r = 8, p = 1), compared in constant time; at least 8 characters | `joop/security.py`, `joop/web/accounts.py` |
| Login throttle: 5 failures lock a name from an address for 15 minutes; caps of 30 failures per address and 50 per name bound guessing spread over many names or addresses | `joop/web/app.py` (`throttled`, `record_failure`), `tests/test_login_lockout.py`, `tests/test_login_security.py` |
| Sessions are signed cookies (`SESSION_SECRET`), `SameSite=Lax`, HTTPS-only when `SECURE_COOKIES=1`, 14 days | `joop/web/app.py` (`SessionMiddleware`) |
| Every form carries a CSRF token compared in constant time | `joop/web/app.py` (`_check_csrf`) |
| One business never reads or changes another's rows: every route that takes a row id is tried with another business's row | `tests/test_tenant_isolation.py` |
| Roles: the owner, staff logins without the owner's sections, a login tied to one person who sees only their own bookings | `joop/web/accounts.py`, `joop/web/app.py` (`OWNER_ONLY`) |
| The founder console is a separate login (`OWNER_PASSWORD`); with no password set it does not exist (404) | `joop/web/saas.py` |
| API keys are stored as SHA-256 hashes and shown once | `joop/models.py` (`api_key_hash`), `joop/api.py` |

## What comes in from outside

| Protection | Where |
|---|---|
| WhatsApp and Instagram webhooks are accepted only with a valid `X-Hub-Signature-256` | `joop/channels/meta.py` (`verify_signature`) |
| A Telegram webhook is accepted only with the business's own secret token | `joop/web/app.py` (`telegram_webhook`) |
| The model only proposes: prices come from the price list, a time is claimed atomically, every booking, order and request is checked by code | `joop/agent/engine.py`; a `prompt_injection` dialogue in every niche's `cases.yaml` |
| A link pasted by an owner is fetched only from public addresses, with the connection pinned to the address checked, redirects checked again and a size limit | `joop/sitefetch.py` |
| A customer's file opens in the browser only if it is a picture, a video or a sound by its own first bytes; anything else is downloaded | `joop/web/media.py` |
| A payment answer that declares a DTD or entities is not parsed | `joop/billing.py` (`fp_parse_response`) |
| Browser headers: `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options` and `frame-ancestors` (only the site chat may be framed), HSTS over HTTPS | `joop/web/app.py` (`security_headers`) |

## What is stored

| Protection | Where |
|---|---|
| Channel and integration tokens are encrypted at rest (Fernet) when `TOKEN_ENCRYPTION_KEY` is set | `joop/crypto.py` |
| A daily backup; its off-site copy is sent only encrypted | `joop/ops.py`, `joop/offsite.py` |
| The container runs as a user without root rights | `Dockerfile` |
| Secrets live in the environment (`.env`), never in the repository | `.env.example`, `.gitignore` |

## The mobile app

| Protection | Where |
|---|---|
| The password and the token leave the phone only over HTTPS; plain http is allowed only to this device or the same Wi-Fi (a laptop running the server at a demo), and the check stands in front of every request | `mobile/lib/core/api_client.dart` (`ApiClient.allowed`, `isLocal`) |
| Sign-in returns a signed token that lives 30 days and names the business and the person. A new company password ends every token of the business, the staff's too; a staff login's new password, or the login switched off, ends that login's — as they end panel sessions | `joop/web/mobile.py` (`TOKEN_DAYS`, `_signed_in`, `_fingerprint`), `tests/test_mobile_sign_in_first.py` |
| `/api/mobile/login` stands behind the panel's login throttle | `joop/web/mobile.py` (`throttled`) |
| Without a token every route of the app's staff side answers 401 to a request it can read, whatever the request says: who is asking is checked before what was sent. A request it cannot read (a missing field, a wrong type) is refused by the framework before any of the app's code runs, with the names of the fields and nothing of a business. With a token, another business's row is never shown, changed or sent; a master's login is refused the whole business's sections (403) | `joop/web/mobile.py` (`_signed_in`, `_staff_only`, `_owner_only`), `tests/test_mobile_sign_in_first.py`, `tests/test_tenant_isolation.py` |
| A token the server no longer accepts is removed from the phone and the sign-in screen opens | `mobile/lib/data/joop_repository.dart` (`restore`) |
| What the app keeps on the phone (the token, the server's address, a customer's visitor token and chats) is left out of Android's cloud backup and of a move to a new phone | `mobile/android/app/src/main/AndroidManifest.xml`, `mobile/android/app/src/main/res/xml/data_extraction_rules.xml`, `mobile/test/android_backup_test.dart` |
| The app hands the phone only two things, through its own small channel instead of a package: an `https://` address to the browser (the billing page, a WhatsApp chat with a customer) and a number of 5–15 digits to the dialer. The dialer only shows the number — the person presses call — so the app asks for no permission to make calls; anything else is refused on the Android side | `mobile/android/app/src/main/kotlin/kg/joop/joop_mobile/MainActivity.kt`, `mobile/lib/core/browser.dart`, `mobile/test/phone_actions_test.dart` |

## What CI checks on every push

`.github/workflows/security.yml`, also once a week:

- **dependencies**: `pip-audit` fails when a pinned package in `requirements.txt` has a known vulnerability;
- **code**: `bandit` fails on a dangerous pattern of medium or high severity. A finding read and found safe is marked
  `# nosec <id> # reason` in the code, and `tests/test_security_checks.py` proves the reason;
- **secrets**: `scripts/check_secrets.py` fails on a find that is not recorded in `.secrets.baseline`. It reads the
  repository twice. detect-secrets reads the files outside the tests for anything that looks like a key, a token or
  a password (the tests are skipped there: they log in with made-up passwords). And every file, the tests and the
  docs too, is read for the shape of a key of a service the project talks to: Anthropic, an OpenAI-style provider,
  Google, a Telegram bot (also inside a Bot API address, percent-encoded or not), Meta and Instagram, GitHub, Render,
  a private key (PEM or a PGP key block). A text that is not UTF-8 is read as well: Windows-1251 (an export from 1C
  or Excel) and UTF-16 (Excel's «Юникод-текст», PowerShell's `>`), with a byte-order mark or without one, Russian
  text included; only binary files are passed over.
  That second reading also runs with the ordinary tests (`tests/test_security_checks.py`). What neither reading sees: a made-up-looking password in a test, and a
  key of a service not on that list.

## Not there yet

- A second factor (a code from an authenticator app) for the founder console and for owners.
- A full Content-Security-Policy for scripts: the pages still use inline scripts.
- Login counters are kept in memory, so they start again when the server restarts.
- The app keeps its token in the app's private storage, not yet in the phone's encrypted key store (Android
  Keystore, iOS Keychain); on iOS the app's data is still part of the phone's backup.
