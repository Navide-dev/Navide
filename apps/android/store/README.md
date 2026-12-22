# Google Play: first release (1.0.0)

Drafts for the first upload of the Navide Android app. Nothing here was sent
to Play Console or Firebase; every step that needs an account, a key or a
Google service is the publisher's own and is listed under "What the publisher
does".

Files:

- `listings/<locale>/` — title, short and full description for the 11 app
  locales. The text is the store copy the user approved on 2026-12-17 (plan
  `navide-app-android_ec3e75`, Goals §1), with "• " before each feature line.
  `python3 apps/android/store/check_listings.py` checks the limits and prints
  the counts.
- `screenshots.md` — graphic asset sizes and the shot list.
- `data-safety.md` — the Data safety form, item by item, with evidence, plus
  the permission notes and open questions.

## Version check

| Item | Value | Source |
|---|---|---|
| applicationId | `dev.navide.mobile` | `app/build.gradle.kts:38` |
| versionName | `1.0.0` | `app/build.gradle.kts:43` |
| versionCode | Gradle property `navideVersionCode`, default `1` | `app/build.gradle.kts:41-42` |
| minSdk | 28 (Android 9) | `app/build.gradle.kts:39` |
| targetSdk / compileSdk | 36 (Android 16) | `app/build.gradle.kts:35,40` |
| Release server | `wss://server.navide.dev/ws` unless `-PnavideServerUrl` is given; a release without `wss://` fails the build | `app/build.gradle.kts:10-11,88-96` |
| Minify / shrink | on for release | `app/build.gradle.kts:65-66` |

- **versionCode for the first upload: `1`** — the default, so the property
  can be left out. That holds only if no build of `dev.navide.mobile` was ever
  uploaded to any track (internal testing included): Play refuses a
  versionCode it has seen once, on any track. Every later upload needs a
  higher number (`-PnavideVersionCode=2`, …). The phone app's version is its
  own (iOS and Android 1.0.0, independent of the desktop's 0.2.x).
- **Target API requirement**: since 2026-08-31 new apps and app updates must
  target Android 16 (API 36) or higher
  (developer.android.com/google/play/requirements/target-sdk). targetSdk 36
  meets it.
- **minSdk 28** keeps Android 9 and later; nothing in Play requires a higher
  minimum.
- **Large screens**: the activity is locked to portrait
  (`app/src/main/AndroidManifest.xml:31`). On Android 16, for an app that
  targets API 36, the system ignores orientation and resizability limits on
  displays 600 dp wide or more, so on tablets and foldables the app runs in
  landscape and resizable windows anyway. Check the layout there before
  uploading tablet screenshots (see `screenshots.md`).

## Build the AAB

Run from `apps/android`, on the publisher's machine (the upload key and the
Firebase file never enter this repo):

```sh
./gradlew :app:bundleRelease \
  -PnavideVersionCode=1 \
  -PnavideGoogleServices=/absolute/path/to/google-services.json
```

- Output: `app/build/outputs/bundle/release/app-release.aab`.
- Signing: the four properties `navideUploadStoreFile`,
  `navideUploadStorePassword`, `navideUploadKeyAlias`,
  `navideUploadKeyPassword` are read from the publisher's own
  `~/.gradle/gradle.properties` (`app/build.gradle.kts:14-17,46-54`). Without
  them the bundle is unsigned and Play will not take it.
- Push: without `-PnavideGoogleServices` the Firebase plugin is not applied
  and the build has no push (`app/build.gradle.kts:19-31`): no notifications
  while the app is closed and no widget wake-ups. The store build should
  include it.
- The file is copied to `app/google-services.json`, which Git ignores; do not
  commit it.

## Release checklist

1. Confirm no earlier upload of `dev.navide.mobile` exists (decides versionCode).
2. Build the AAB as above, with the upload key and `google-services.json`.
3. Install the release build on a real phone once (via an internal testing
   track or `bundletool`) and pair it with a desktop on production: pairing,
   a permission prompt answered, a push received with the app closed, a
   widget on the home screen.
4. Play Console → create the app (`dev.navide.mobile`, free, app).
5. Play App Signing: keep it on (default for new apps). Google holds the app
   signing key; the publisher keeps only the upload key. Do not export,
   upload or copy any key from this repo's tooling.
6. Store listing: paste `listings/<locale>/` for each language; upload the
   graphics in `screenshots.md`.
7. App content: privacy policy `https://navide.dev/privacy/mobile/`; Data
   safety from `data-safety.md`; App access (see below); Ads: none; content
   rating questionnaire; target audience (adults, not designed for children).
8. Upload the AAB to internal testing first, then closed / production.
9. After the release goes live, record it with `ship_log_record`.

## What the publisher does

All of these need the publisher's own sign-in or keys; agents do not do them:

- Sign in to Play Console and Firebase, create the app and the Firebase
  Android app for `dev.navide.mobile`, and download `google-services.json`.
- Create the upload key and put its four properties in
  `~/.gradle/gradle.properties`.
- Build and upload the AAB; submit the listing, Data safety and App access.
- App access: the release build talks only to production and has no demo
  computer (the demo exists only in debug builds:
  `app/src/main/java/dev/navide/mobile/connection/Transports.kt:10-16`,
  `app/src/main/java/dev/navide/mobile/ui/PairingScreen.kt:270`). Without a paired desktop the app shows only the
  pairing screen, so Play's reviewers need instructions and a way in. See the
  open question in `data-safety.md`.
- If the developer account is a personal account created after
  2023-11-13, Play requires a closed test with at least 12 testers for 14
  days before production access.
