# Navide for iOS

The native iOS app (Swift, SwiftUI, WidgetKit). It speaks the same protocol as
the native Android app in `apps/android` and shows the same screens and copy;
`apps/docs/mobile/protocol.md` is the protocol reference.

- iOS 17 or later, iPhone. Xcode 16 or later opens `Navide.xcodeproj`
  (folders are synchronized, so new files need no project edits).
- No Apple developer account is needed for the simulator: the app is signed
  "to run locally".
- Debug builds have no server address and talk to the built-in demo computer;
  set the build setting `NAVIDE_SERVER_URL=wss://…` to use a real server, such
  as staging (`ws://` is accepted in Debug builds only). Release builds use
  `wss://server.navide.dev/ws`, and a Release build without a `wss://` address
  fails.

## Layout

| Folder | What is in it |
|---|---|
| `Navide/Core` | Protocol: encoding, Ed25519, pairing, signed messages, frames, models, Keychain |
| `Navide/Transport` | `ServerTransport` (one WebSocket) and `MockTransport` (the demo computer) |
| `Navide/UI` | SwiftUI screens |
| `Navide/Resources` | String catalogs (copied from the Android strings) and the desktop's status words |
| `NavideTests` | Unit tests |

## Tests

```sh
xcodebuild test -project Navide.xcodeproj -scheme Navide \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro'
```

## Screenshots

Debug builds read a few launch arguments so a screen can be shown without
touching the UI, e.g.
`xcrun simctl launch booted dev.navide.mobile.nt -NavideDemoPaired YES -NavideTab notifications`.
See `Navide/UI/LaunchOptions.swift`. Release builds ignore them.

## Ed25519 signing

The phone signs every dispatch and every answer with its Ed25519 key, and the
desktop rebuilds the signed bytes to check them.

**Why not CryptoKit.** `Curve25519.Signing.PrivateKey.signature(for:)` adds
randomness: the same key and message give a different (still valid) signature
each time. The protocol's test vectors were produced by the TypeScript client
and the Android app reproduces them byte for byte, so the iOS app must too.
Signing therefore uses `Navide/Core/Ed25519.swift`, a port of TweetNaCl's
deterministic RFC 8032 signer (SHA-512 from CryptoKit). Verification is
deterministic, so it still uses CryptoKit (`Ed25519.verify`).

**Vectors checked** (`NavideTests`):

- Public keys of the fake seeds `01..20` and `a0..bf` (`PairingCryptoTests`).
- The v1 and v2 pairing-approval signatures made by the TypeScript desktop
  code, signed again here and compared byte for byte, and verified.
- The dispatch signature and the answer (v2) signature from the TypeScript
  client (`SigningTests`), plus the protocol strings and digests around them:
  pairing code, code proof, code hash, prompt digest, `sha256hex`.
- RFC 8032 §7.1 TEST 1, TEST 2, TEST 3 and TEST SHA(abc) (`RFC8032Tests`):
  seed to public key and the signature, byte for byte.
- Cross-checks against CryptoKit (`Ed25519Tests`): for random seeds the public
  key equals CryptoKit's, every signature this code makes verifies with
  CryptoKit, and a changed message or signature does not.

**The private key in memory.** The 32-byte seed is a Keychain item that is
`WhenUnlockedThisDeviceOnly` (never synchronized, never in a backup, never
moved to another phone). The app does not keep it: `AppModel.phoneKeys()`
reads it for each signature, `PhoneKeys` copies it into memory it allocates
itself, and its `deinit` overwrites that memory with `memset_s` once the
transport has signed and let go. Inside `Ed25519.sign` the expanded key, the
nonce input, the nonce hash before and after reduction, the reduction buffer
and the scalar accumulator are zeroed before returning. The buffer the
Keychain returns cannot be cleared: it is an immutable `CFData`, so the app
only copies it out and keeps it as short-lived as possible. This is best
effort: Swift may still make short-lived copies (for example inside the field
arithmetic or CryptoKit's SHA-512) that it does not let us clear.

**When the Keychain cannot be read** (the phone is locked, or a temporary
error), nothing is signed and the stored key is left alone; the user sees
"unlock your phone and try again". A new key is made only when there is none
yet (`errSecItemNotFound`), and a stored item is written with add-then-update,
never delete-then-add, so a failure can never replace the key a desktop trusts.
