# Data safety form and permissions

The answers the user approved on 2026-12-17 (plan `navide-app-android_ec3e75`,
Goals §4), checked line by line against the code on
`review/android-0259-batch` on 2026-12-21. Where the code and the approved
answer differ, or the code adds something the approval did not cover, the
item is marked **OPEN** and listed at the end for the user to decide.

Paths: `M/` = `apps/android/app/src/main/java/dev/navide/mobile/`,
`app/` = `apps/android/app/`, `protocol.md` = `apps/docs/mobile/protocol.md`.

Rules used (Play Console Help, "Provide information for Google Play's Data
safety section", answer 10787469):

- End-to-end encrypted data that the developer cannot read need not be
  declared.
- Data passed to a service provider that processes it on the developer's
  behalf is not "sharing".
- Data processed only on the device, never sent off it, is not "collected".
- Data collected by SDKs in the app counts as the app's own collection.

## Analytics and crash reports (Q27)

The phone app's own code sends **no analytics and no crash reports**:

- No analytics or crash-reporting SDK is a dependency: no Firebase
  Analytics, Crashlytics, Sentry or similar (`app/build.gradle.kts:103-126`,
  `apps/android/gradle/libs.versions.toml`). Firebase is used only for
  Messaging (`firebase-messaging`).
- No uncaught-exception handler, no `Log.*` calls and no `println` anywhere
  in `M/` (searched 2026-12-21).
- Errors from Navide Cloud carry no message text, "so nothing sent or
  received can end up in a log or crash report" (`M/cloud/CloudAccount.kt:34-38,108-121`).

Q27 (A2 local usage counts; B/C opt-in anonymous statistics and crash
reports) is about the **desktop** app. It does not apply to the phone app,
which has no such feature.

One thing comes from SDKs, not from Navide's code: **Google's ML Kit
barcode scanner** (`com.google.mlkit:barcode-scanning` 17.3.0, used for the
pairing QR code) itself sends Google device information (maker, model, OS
version), app information (package name, version), a per-installation
identifier, and performance metrics and error codes "for diagnostics and
usage analytics", over HTTPS, not shared with third parties (ML Kit "Data
disclosure", developers.google.com/ml-kit/android-data-disclosure, read
2026-12-21). The approved answer said "no analytics SDK" and did not cover
this. **Decided 2026-12-21: declare it** (see "Device or other IDs" and
"App info and performance").

## Overview questions

| Question | Answer | Evidence |
|---|---|---|
| Does your app collect or share any of the required user data types? | **Yes** (collects); shares: **No** | sections below |
| Is all of the user data collected by your app encrypted in transit? | **Yes** | The relay connection must be `wss://` (TLS): `M/connection/ServerUrl.kt:7`, `M/connection/ServerTransport.kt:77`; release build fails without `wss://`: `app/build.gradle.kts:88-97`. Firebase and ML Kit send over HTTPS (their disclosure pages). |
| Do you provide a way for users to request that their data be deleted? | **Yes** | In app: Settings → Navide Cloud → Delete Account, password required (`M/ui/CloudScreens.kt:205-264`, `M/cloud/CloudAccount.kt:181-186`). Unpair per computer or all (`protocol.md:113-148`, `M/unpair/Unpair.kt`). Removing a widget deletes its copy in the account. Uninstalling deletes everything on the phone. Desktop: `account.delete {password}`. Web: the server API is live but the page is not (see "Account deletion" and OPEN 4). |
| Does your app allow users to create an account? | The app **signs in** to an existing Navide Cloud account; there is no sign-up in the app (strings have Sign In, Forgot password, Sign Out, Delete Account only: `app/src/main/res/values/strings.xml:246-264`). Accounts are created on the desktop / `cloud.navide.dev`. | OPEN 4 |
| Independent security review | No | — |
| Ads / Advertising ID | No ads; no `AD_ID` permission; no advertising-ID code (no `AdvertisingIdClient` in `M/`) | `app/src/main/AndroidManifest.xml:4-9` |

## Data types

"Collected" means sent off the phone to Navide Cloud (the relay) or to a
Google SDK service. Everything is processed for **App functionality**
unless stated; nothing is used for advertising or marketing; nothing is
sold or shared with third parties.

### Personal info

| Type | Collected? | Required? | Purpose | Evidence |
|---|---|---|---|---|
| Email address | **Yes** | Optional (only when the user signs in to Navide Cloud, needed for widgets) | App functionality, Account management | `M/cloud/CloudAccount.kt:126-127` sends `email` and `password` in `mobile.account.login`; email kept on the phone in the Keystore-sealed store (`:66-70`) |
| User IDs | **Yes** | Optional (same) | App functionality, Account management | account token issued at sign-in and sent as `accountToken` in `mobile.hello` (`M/cloud/CloudAccount.kt:99-104`, `protocol.md:1090-1100`) |
| Name, address, phone, race, etc. | No | — | — | The account's display name is received from the server, not entered on the phone (`M/cloud/CloudAccount.kt:137-141`) |

**Decided 2026-12-21: both "optional".** Evidence: they are sent only by
the Navide Cloud sign-in (`M/cloud/CloudAccount.kt:126-127`), which the
user starts from Settings → Navide Cloud; pairing sends no email or account
(`M/connection/ServerTransport.kt:180-201`), and "dispatch, prompts, events
and the roster need only the pairing credential" (`protocol.md:1102-1107`).
Without signing in the app still pairs, shows panes, notifies and answers;
only agent widgets need the account. (The 12-17 approval had said
"required".)

The password is sent to sign in and to delete the account
(`M/cloud/CloudAccount.kt:127,184`) and is never stored on the phone.
Play has no "password" data type; nothing to declare beyond the account.

### Messages

Collected, **not shared**, **encrypted in transit** (TLS; the server can
read it), **deletable**: deleting the account removes `mobile_events` at
once; unpairing ends the relay's routing for that computer; buffered
replies expire after 24 h.

| Type | Collected? | Required? | Purpose | Evidence |
|---|---|---|---|---|
| Other in-app messages | **Yes** — not ephemeral (some of it is stored) | Required (core feature) | App functionality | Instructions sent to a pane (`mobile.dispatch`, `text`: `M/connection/Frames.kt:209-214`) and answers to prompts (`mobile.prompt.answer`, `text` / options: `:221-231`) go to the user's own computer through the relay in TLS, not end-to-end encrypted (`protocol.md:242-332`); the server holds them only in memory. Pane replies are buffered in server memory for up to 24 h while the phone is offline (`protocol.md:334-342`). Recent-work event titles (`mobile.event`, `title`: `protocol.md:344-351`) are **stored in plaintext in the server database** (`mobile_events.title`, at most 200 characters, 50 per computer). Server facts: Navide-Server (private), per Server pane 2026-12-21. |
| Emails, SMS/MMS | No | — | — | — |

### App activity

| Type | Collected? | Purpose | Evidence |
|---|---|---|---|
| Other user-generated content or actions | **Yes**, processed ephemerally | App functionality | Changing a computer's Navide settings and answering confirmation cards from the phone sends signed frames to the user's computer (`protocol.md:362-663`, `M/settings/SettingsController.kt`). The server relays them in TLS and keeps them only in memory (Navide-Server (private), per Server pane 2026-12-21), so "processed ephemerally" applies. Not shared; deleted with the account. (The 12-17 approval had "not declared"; changed so the form matches what the server handles.) |
| App interactions, search history, installed apps | No | — | — |

### Device or other IDs

| Type | Collected? | Required? | Purpose | Evidence |
|---|---|---|---|---|
| Device or other IDs | **Yes** | Required | App functionality | Phone public key and nonce at pairing (`M/connection/ServerTransport.kt:199`); `phoneId` / pairing id issued at approval (`protocol.md:47-58`); FCM push token in `mobile.push.register` (`M/widgets/WidgetPush.kt:56-63`, `M/push/FcmPush.kt:40-52`); Firebase installation ID created by the Firebase SDK (Firebase "Play data disclosure"). |
| Device or other IDs (ML Kit) | **Yes**, collected by the ML Kit SDK | Required (sent whenever the scanner runs; no setting turns it off) | **Analytics** | ML Kit's per-installation identifier, "not intended to uniquely identify a user or physical device", for diagnostics and usage analytics (ML Kit "Data disclosure"); the SDK: `app/build.gradle.kts:117`, used at `M/ui/QrScanner.kt:34`. Decided 2026-12-21. |

The phone's **device name** (`Settings.Global.DEVICE_NAME`, else
`Build.MODEL`) is sent at pairing so the computer can show which phone asks
(`M/NavideViewModel.kt:603-605`, `M/connection/ServerTransport.kt:201`).
No `ANDROID_ID`, IMEI, serial number or advertising ID is read anywhere in
`M/`.

### App info and performance

| Type | Collected? | Evidence |
|---|---|---|
| Crash logs | **No** (no crash reporting in the app) | see "Analytics and crash reports" |
| Diagnostics | **Yes**, collected by the ML Kit SDK, purpose **Analytics** (diagnostics), required, not shared. Navide's own code sends none. | ML Kit "Data disclosure": device info (maker, model, OS version), app info (package name, version), performance metrics, API configuration, error codes. Decided 2026-12-21. |
| Other app performance data | No (Firebase Messaging sends its app version and SDK "user agent", which Firebase says is not linked to a user or device; used only to deliver messages) | Firebase "Play data disclosure" |

### User content not declared (end-to-end encrypted)

| Data | Why not declared | Evidence |
|---|---|---|
| Agent widget definitions, data and key-value values; cloud data space | End-to-end encrypted with the account's widget key `K` (AES-256-GCM), held only on the user's computers and phones; widget ids and key names replaced by HMAC ids; the relay sees only sizes and times. Google's E2EE exception applies. | `protocol.md:956-972,1223-1235` |

### Not collected

Location, contacts, calendar, photos and videos, audio, files and docs,
health and fitness, financial info, web browsing: **No**. The app has no
permission for any of them (`app/src/main/AndroidManifest.xml:4-9`).

- **Camera frames**: decoded on the phone by ML Kit's bundled model,
  looking for QR codes only; frames are not stored or sent
  (`M/ui/QrScanner.kt:34,43-50`). Not "collected".
- **Read replies aloud**: the reply text goes to the phone's own
  text-to-speech engine (`M/local/PhoneOutput.kt:84,101-108`). A voice marked
  "(needs internet)" is the engine's network voice
  (`M/local/PhoneOutput.kt:92`); the engine is the system's, chosen by the
  user, not part of the app. Not declared.

## Account deletion (server side)

Source: Navide-Server (private), per Server pane 2026-12-21 (Navide-Server main `f97226d`, production `799861f`).

- In the app: `mobile.account.delete {password}` (`M/cloud/CloudAccount.kt:181-186`).
  On the desktop: `account.delete {password}`.
- Web self-service: the API is live — `POST /api/account/delete/request
  {email, password}` mails a 6-digit code (30 min, single use, 5 tries),
  `POST /api/account/delete/confirm {email, code}` deletes at once. The page
  `https://cloud.navide.dev/account/delete` returns **404** today, so the
  form's web deletion URL is **not filled** until it is live (OPEN 4).
- Removed at once, in one transaction, no grace period: devices, sessions,
  messages, mobile phones and pairings, mobile dispatches, mobile events,
  all widget tables, mobile audit, members, and by cascade sync items,
  blobs, shares and share links; then device tokens. Stored objects in S3
  are deleted at once with an hourly retry, gone within about 1 h 15 min.
- Not deleted / kept: org grant rows left behind (a Server bug, OPEN 8);
  database snapshots taken before each deploy, kept 30 days (OPEN 9).
  Unknown, to ask AWS: database automated-backup retention, S3 versioning,
  container log retention (OPEN 10).
- What the server keeps while the account exists: relayed commands and
  answers only in memory (plaintext to the server, TLS on the wire);
  confirmation cards up to 1 day; pane replies up to 24 h in memory while
  the phone is offline (lost on a server restart); completion-notification
  titles (pane name and fixed status words, the last 50) and the pane list
  in the database, deleted with the account; widget and sync data
  end-to-end encrypted. Share links are turned off in production.
- Backups (as stated on the website privacy page, navide-web PR #63):
  automated backups kept up to 7 days; the expiry of pre-deploy snapshots
  is still to be decided by the user (the Server pane saw 30 days today).

## Data on the phone (for the privacy policy, not a form item)

- Private key, pairing credentials, Navide Cloud sign-in and the
  conversation history are encrypted with an AES-256-GCM key in Android
  Keystore (`M/identity/SecureStore.kt:25-29,60-65,188-210`).
- App data is excluded from cloud backup and device transfer
  (`app/src/main/AndroidManifest.xml:19-21`,
  `app/src/main/res/xml/data_extraction_rules.xml`).
- Agent widget content received on the phone is written as plain files in
  the app's private storage (`M/widgets/AgentWidgetStore.kt:32-38,163-171`),
  not sealed with the Keystore key. **Decided 2026-12-21**: the wording is
  "stored on the phone, protected by Android's device encryption", never
  "all encrypted".

### Privacy policy text to change (not in this repo)

The live policy at https://navide.dev/privacy/mobile/ is built from the
`navide-web` repo (github.com/Navide-dev/navide-web, `origin/main`), which
has it in **3 languages**, not 11; nothing in this repo holds it (the
handoff copies in the main checkout's `.agent-team/manual/2026-12-17/privacy-mobile/`
are ignored by Git). The sentence is at:

- `content/legal/privacy/mobile/en-US.md:3` (front-matter `summary`) and `:9`
- `content/legal/privacy/mobile/zh-TW.md:3` and `:7`
- `content/legal/privacy/mobile/ja-JP.md:3` and `:7`
- built copies in `dist/privacy/mobile/index.html` and `dist/llms.txt:36`
  (regenerated by the site build)

Proposed replacement for that paragraph's second sentence (the website
pane edits `navide-web`; this branch does not):

- en-US: "Your keys, pairing credentials and the messages and replies are
  stored encrypted on the phone; widget content is stored on the phone,
  protected by Android's device encryption. None of it is included in cloud
  backups or transferred to a new phone."
- zh-TW：「金鑰、配對憑證、訊息與回覆紀錄都加密存在手機上；小工具內容存在手機上，受 Android 的裝置加密保護。這些資料都不會進入雲端備份，也不會轉移到新手機。」
- ja-JP：「キー、ペアリングの資格情報、メッセージと返信の履歴は暗号化してスマートフォンに保存されます。ウィジェットの内容はスマートフォンに保存され、Android の端末暗号化で保護されます。いずれもクラウドバックアップには含まれず、新しいスマートフォンにも移行されません。」

### Possible follow-up: app-key encryption of widget content at rest

Seal the widget store with the same Android Keystore AES-256-GCM key that
`SecureStore` already uses (`M/identity/SecureStore.kt:165-210`), so the
policy could say "all encrypted" again.

- Change: `AgentWidgetStore`'s single `write` (`:164`) and its five reads
  (`:66,70,91,133,147,153`) go through a seal / open pair; old plain files
  are read once and rewritten sealed (or dropped and synced again from the
  account, since the account copy is the source).
- The home-screen widget reads the same store in the same process
  (`M/widgets/AgentWidgetStore.kt:35`), so the Keystore key is available
  there too; widgets do not run before the first unlock (the app is not
  direct-boot aware), so no locked-device case.
- Risks: a Keystore key that is lost or invalidated makes the cache
  unreadable — handle as "no widgets held" and sync again; one AES-GCM pass
  per read costs little at these sizes (widgets are a few KiB).
- Effort: about 1 day on Android (code, migration, unit tests for
  seal/open, migration and a corrupt file), plus one test pass of the
  widgets on a phone. No server or desktop change. iOS has its own store
  and is a separate estimate.

## Push notifications through Google

**Push provider: Expo (exp.host) or none today; direct FCM later — pending
AWS / commander.** Production Navide-Server sends push either through Expo
or not at all (default `NAVIDE_PUSH_PROVIDER=none`; the production value is
being asked from AWS). A direct-FCM branch (`feat/push-fcm`, `081a9e3`) is
not merged; once live, push goes Server → FCM without Expo. Either way the
provider is a service provider, not "sharing". The Android app itself has
no Expo code; see open question 11.

Payload the Server sends (Navide-Server (private), per Server pane
2026-12-21): push token; `title` = pane name, falling back to the
**workspace name** when there is no pane name; a fixed-string body; `data`
= `kind`, the computer's `deviceId`, `workspace`, `paneName`, plus an event
field. No pane output, prompt text or message content. The phone builds its
own text from `data` and never shows the workspace (branch
`fix/android-push-no-workspace-0259`); the Server's title fallback to the
workspace name should be dropped too, and `data.workspace` still reaches
the provider in the clear. The push data is **not end-to-end encrypted**: it carries the
computer id, workspace name, pane name and the kind of event in the clear
(`protocol.md:353-360`), and the notification shows the workspace name as
its second line (`M/push/FcmPush.kt:118-120`). The pane name and workspace
pass through Google in plain text. Decided 2026-12-21: the notification shows the pane name and kind only (branch `fix/android-push-no-workspace-0259`); the payload stays as is, without further encryption (open question 5).

A store build has push only when built with `google-services.json`
(`app/build.gradle.kts:19-31`); see `README.md`.

## Permissions declaration notes

From `app/src/main/AndroidManifest.xml`, plus permissions added by
libraries (seen in an earlier merged debug manifest; recheck on the release
build's merged manifest before upload).

| Permission | Kind | Why | Play Console declaration |
|---|---|---|---|
| `CAMERA` (`:5`) | Runtime, asked only when the user taps "Scan pairing code" (`M/ui/PairingScreen.kt:138-141,280`) | Scan the pairing QR code; camera optional (`uses-feature … required="false"`, `:10`) | None needed (not a restricted permission). Mention in the privacy policy (already there). |
| `POST_NOTIFICATIONS` (`:9`) | Runtime (Android 13+), asked after pairing or when a notification kind is turned on (`M/ui/NotificationPermission.kt:31-34`) | Notifications | None |
| `INTERNET` (`:4`), `VIBRATE` (`:7`) | Normal | Relay connection; vibration setting | None |
| `WAKE_LOCK`, `ACCESS_NETWORK_STATE`, `RECEIVE_BOOT_COMPLETED`, `FOREGROUND_SERVICE` | Normal, from WorkManager / Firebase | Widget catch-up work, push | No `FOREGROUND_SERVICE_<TYPE>` permission is declared, so no foreground-service declaration is expected. Confirm on the release merged manifest. |
| `com.google.android.c2dm.permission.RECEIVE` | From Firebase Messaging | Push | None |

No location, contacts, SMS, call log, storage, `QUERY_ALL_PACKAGES`,
accessibility or exact-alarm permission. The only `<queries>` entry is the
text-to-speech service (`app/src/main/AndroidManifest.xml:12-16`).

## Open questions for the user

1. **ML Kit telemetry** — decided 2026-12-21: declared (Device or other IDs
   → Analytics; Diagnostics → Analytics), collected by the ML Kit SDK.
2. **Email and user IDs** — decided 2026-12-21: optional.
3. **Widget content at rest** — decided 2026-12-21: "stored on the phone,
   protected by Android's device encryption"; the policy edit belongs to
   `navide-web` (see "Privacy policy text to change"); app-key encryption is
   a possible follow-up.
4. **Account deletion on the web.** The server API is live but
   `https://cloud.navide.dev/account/delete` is 404 (per Server pane
   2026-12-21); leave the form's URL empty until the page ships. The form asks for a web link where users
   can ask for account deletion. The approved plan says deletion works in
   the app and on the web; which URL is it (for example a page on
   `cloud.navide.dev`), and is it live?
5. **Push content through Google.** Pane name and workspace name go through
   FCM unencrypted, and notifications show the workspace. The approved plan
   said push content is end-to-end encrypted and notifications show only the
   pane name and kind. Decided 2026-12-21: notifications show the pane name
   and kind only (workspace line removed on `fix/android-push-no-workspace-0259`);
   the commander confirmed push carries only the pane name and fixed
   text, so the payload is not encrypted further. The provider still sees
   the pane name and `data.workspace`; the Server's title fallback to the
   workspace name should be dropped (Server side).
6. **App access for Play review.** The release build has no demo computer,
   so reviewers see only the pairing screen. Provide reviewer instructions
   with a test desktop, or allow the demo computer in release builds?
7. **Store text and encryption.** The listing does not claim an
   "end-to-end encrypted relay", and should not: only widgets and the cloud
   data space are end-to-end encrypted; panes, prompts, messages and replies
   are encrypted in transit (TLS) and signed, and the relay can read them.
8. **Org grant rows survive account deletion** (Server bug, per Server pane
   2026-12-21): fix on Navide-Server before claiming "all data deleted".
9. **Pre-deploy database snapshots** still hold deleted accounts (30 days
   today, per the Server pane); the expiry is the user's decision tonight.
   The policy and this form must state the same number.
10. **Retention still unknown** — S3 versioning and container logs: ask
   AWS. Automated backups: up to 7 days (navide-web PR #63).
11. **Expo is not involved on Android.** The website page (PR #63) says
   Android push goes through Expo's push service and Google FCM. The
   Android app has no Expo code at all: no `expo-notifications`, no
   `exp.host`, no `ExponentPushToken` (searched `apps/android`; the only
   hits are comments naming "the removed Expo app"). It registers a raw FCM
   token from `FirebaseMessaging.getToken()` (`M/push/FcmPush.kt:41-52`) as
   `pushToken`, `platform:"android"` (`M/widgets/WidgetPush.kt:56-63`). Whether
   Navide-Server still sends Android pushes through Expo is a Server
   question; if it does not, the website sentence should name only Google
   FCM for Android.
