# Store graphics and screenshots

Requirements as given in Play Console Help, "Add preview assets to showcase
your app" (support.google.com/googleplay/android-developer/answer/9866151),
read 2026-12-21.

## Required and recommended assets

| Asset | Required? | Size | Format | Count |
|---|---|---|---|---|
| App icon | Required | 512 × 512 px | 32-bit PNG with alpha, ≤ 1024 KB | 1 |
| Feature graphic | Required | 1024 × 500 px | JPEG or 24-bit PNG (no alpha) | 1 |
| Phone screenshots | Required (at least 2 across device types) | each side 320–3840 px, long side ≤ 2.3 × short side; 9:16 portrait | JPEG or 24-bit PNG (no alpha), ≤ 8 MB each | 2–8; **4 or more at ≥ 1080 × 1920** to be eligible for promotion |
| 7-inch tablet screenshots | Optional | 1080–7680 px, 9:16 or 16:9 | as phone | up to 8; 4 or more recommended |
| 10-inch tablet screenshots | Optional | 1080–7680 px, 9:16 or 16:9 | as phone | up to 8; 4 or more recommended |

Notes:

- App icon: the launcher icon is an adaptive vector icon
  (`app/src/main/res/mipmap-anydpi/ic_launcher.xml`,
  `res/drawable/ic_launcher_foreground.xml`); no 512 × 512 PNG exists in the
  repo yet. Export one from the same artwork, full square (Play applies the
  mask and shadow), no text or badges.
- Feature graphic: no file exists yet. Keep the logo and name near the
  centre; avoid pure white, black or dark grey backgrounds; alt text ≤ 140
  characters. One per language, or one with no text.
- Screenshots: real app screens only, status bar clean (full battery and
  signal, no notifications), UI in the first three, captions under 20 % of
  the image if any. Light theme, portrait.
- Tablets: the app is portrait-locked, but on Android 16 the system ignores
  that on screens 600 dp wide or more (targetSdk 36), so check the app on a
  tablet before shooting. Skip tablet screenshots for 1.0.0 if the layout is
  not ready; they are optional.

## How to get clean demo states

Screenshots come from a **debug** build, which runs the built-in demo
computer (fictional panes, no server; `app/src/main/java/dev/navide/mobile/connection/Transports.kt:10-16`,
`app/build.gradle.kts:57-59`). On the pairing screen choose "Use demo
computer". Set Settings → Appearance → Light first.

Debug-only intent extras (`app/src/main/java/dev/navide/mobile/MainActivity.kt:36-44,101-120`), passed with
`adb shell am start -n dev.navide.mobile/.MainActivity --ez <name> true` (or
`--es <name> <value>` for strings):

| Extra | Type | Effect |
|---|---|---|
| `demoHideRows` | bool | Settings without the demo's own rows ("Demo mode…", "Simulate removal") — use for every Settings shot |
| `demoPermissionCards` | bool | adds the plain-words permission prompts and cards |
| `demoSecondComputer` | string | shows a second paired computer with this name |
| `demoRemovedComputer` | string | shows a computer that removed this phone |
| `demoPairAnother` | bool | opens "Pair Another Computer" |
| `demoNeedsAnotherComputer` | bool | widgets in "needs to pair another computer" |
| `demoUnknownComputer` | string | marks that widget id as from a computer not paired yet ("" clears) |
| `demoDesktopOld` | bool | the demo computer reports an old Navide (true) or the current one (false) |
| `cloudSignedIn` | string | starts signed in to the stand-in Navide Cloud with this email (use `you@example.com`) |
| `cloudSignedOut` | bool | starts signed out |
| `cloudScreen` | string | opens a Navide Cloud page: `signin`, `account`, `signout`, `delete`, `widgets` |
| `demoWidgetSpace` | string | Agent widgets page space state: `usage`, `widgetsFull`, `storageFull`, `both` |
| `demoNoKey` | bool | Agent widgets page says nothing came from this account yet |
| `debugInAppLanguage` | bool | shows the in-app language list instead of the system page |

Known demo quirk: demo notification banners appear often and can cover the
top of the screen (plan `navide-app-android_ec3e75`, note n8); wait for one
to clear before capturing. Demo panes sit in a workspace named `demo-site`;
that name shows on screen.

## Shot list (phone, light theme, portrait, 1080 × 1920 or larger)

Order matches the listing's feature lines. Shoot each in all 11 languages
(App language in Settings, or the system per-app language).

1. **Pane overview** — Panes tab with several panes: working, idle, one
   "Needs your approval", one "Has a question for you".
2. **Approve from your phone** — a pane with a permission card open
   (`demoPermissionCards`), Allow / Reject buttons visible.
3. **Answer a question** — a pane's question with its options.
4. **Send work** — a pane's conversation: a sent instruction marked
   Delivered and the pane's reply.
5. **Notifications** — Notifications tab with finished / approval / question
   entries.
6. **Home screen widgets** — the home screen with one or two Agent widgets
   placed, plus the Agent widgets page in the app.
7. **Pairing** — the six-digit check screen after "Use demo computer".
8. **Computer settings** — a computer's settings list, or a confirmation
   card (`demoHideRows` on).

Tablet sets (if shot): 1, 2, 4, 6 at 7" and 10".
