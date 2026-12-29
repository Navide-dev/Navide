# Mobile client protocol (v1)

What the phone sends and expects. JSON text frames over one WebSocket.

## Pairing

1. The desktop shows a QR code:
   `navide://pair?v=1&d=<desktopId>&k=<desktopKey>&n=<desktopNonce>&c=<code>&p=<mobileProtocol>&name=<computer name>`
   `desktopKey` is the desktop's Ed25519 public key (base64url). The code is
   single use and expires within minutes. The QR carries no credential.
   `name` (optional, URL-encoded, at most 64 characters) is the computer's
   name, shown when the phone asks whether to pair. It proves nothing: before
   showing it the phone treats every whitespace character (newline and tab
   included) as a space, drops the other control and format characters
   (Unicode Cc and Cf, bidi overrides included), collapses space runs to one
   space, trims both ends, cuts it to 64 code points (Unicode scalar values),
   trims the end again, and falls back to the id when it is empty. It is not part of the code, proof or any
   signature; the six digits are still the check.
   `p` is the computer's `mobileProtocol` (see "Version handshake"), a whole
   number from 1 to 1000 in ASCII digits, first sent by desktop Navide 0.2.60.
   App 1.0.0 needs `2` or more. When `p` is missing, malformed or lower, the
   phone contacts nobody: it sends no code, key or name, and tells the user to
   update Navide on the computer and scan again. `p` proves nothing, anyone can
   write it: every check below stays as it is, and so does the version check on
   `mobile.pair.approved`.
2. The phone sends
   `{type:"mobile.pair.redeem", codeHash, proof, desktopId, phoneKey, phoneNonce, deviceName}`.
   The pairing code itself never leaves the phone: `codeHash` is the hex
   SHA-256 of the code, and `proof` is
   `base64url(HMAC-SHA256(key = code, "navide/mobile-proof/v1" ‖ phoneKey ‖ phoneNonce))`.
   The desktop also registers only the hash, so the server stores hashes and
   never sees the code. The desktop recomputes `proof` from the code it made
   and drops a request whose proof does not match, so a request that did not
   come from a phone that scanned the QR code never reaches the screen.
   Replies: `{type:"mobile.pair.pending"}`, or
   `{type:"error", code}` with `code` one of `rate_limited` (too many
   attempts), `invalid_code`, `expired` (the code is stale),
   `desktop_offline` (the computer is not online; shown as such, not as a
   network error) or `phone_limit` (see below).
3. Both screens show six digits:
   `sha256("navide/mobile-pair/v1" ‖ desktopKey ‖ phoneKey ‖ desktopNonce ‖ phoneNonce)`,
   first four bytes as a big-endian integer, mod 1,000,000. The desktop key
   comes from the camera, so a relay that substitutes the phone key makes the
   digits differ.
   - Scanned in the app (the user points the camera at their own screen): the
     phone shows the digits with "Check that your computer shows the same six
     digits" (zh-TW 「請確認電腦上顯示的六位數和這裡一樣」).
   - Opened from outside the app (a `navide://pair` link from the camera app,
     a browser or another app): anyone can make such a link, name included,
     for a computer of their own. The phone does not show the digits; it asks
     "Enter the six digits shown on your computer" (zh-TW
     「輸入電腦上顯示的六位數」) and goes on only when they match its own. Until
     then an approval that arrives is held, never stored; a wrong entry, or
     leaving, ends the pairing and drops the approval.
4. The user presses Trust on the desktop. The phone receives
   `{type:"mobile.pair.approved", phoneId, token, deviceName, signature}`, where
   `signature` is the desktop's Ed25519 signature over
   `"navide/mobile-approval/v1\n<desktopId>\n<phoneKey>\n<phoneNonce>"`.
   The phone verifies it with the key from the QR before storing anything.
   The frame also carries `pairingId`, a value the computer makes for this
   pairing (base64url, 16 random bytes); the phone stores it with that
   computer and names it when it unpairs.
   A declined request arrives as `{type:"mobile.pair.rejected", reason?}`.
   `reason` is `"declined"` (the person on the computer said no) or
   `"bad_proof"` (the code did not match the one on the computer's screen;
   that code is used up, so the phone asks for a new one), or absent (an
   older computer): treat absent like `"declined"`. A request
   nobody answers within five minutes ends with `{type:"error", code:"expired"}`
   after `pending`, which the app shows as a timeout ("scan the code again").

A phone pairs several computers by pairing each one. The relay takes
`mobile.pair.redeem` only on a connection that has sent no `mobile.hello`
and has no pairing request pending. On any other connection (one with a
paired hello, one with an `accountToken`-only hello, a computer's, or one
already waiting on a redeem) it answers `{type:"error", code:"unsupported"}`;
a failed hello closes the connection. Every approval issues a
new random `phoneId` and `token`; the phone's existing credentials stay valid
and untouched. A phone may use one `phoneKey` for all its pairings (each
signature binds the `phoneId` or nonce, so none can be replayed across
credentials). A phone may hold at most 10 active credentials per account
(`PHONE_LIMIT`, set by `NAVIDE_MOBILE_MAX_PHONES` on the relay). The relay
checks it at `mobile.pair.redeem`, after it has matched the pairing code
(the computer verifies `proof`) and before the request goes to the computer,
so nobody without a valid code can learn how many phones an account has. When the limit is reached it
answers `{type:"error", code:"phone_limit"}`, does not disturb the computer
and does not use up the pairing code. It checks again when the computer
approves (two phones pairing at once): the computer gets `PHONE_LIMIT`, the
phone gets the same `{type:"error", code:"phone_limit"}` and the request is
dropped, so the phone does not wait out the five minutes.

## Session

One credential (`phoneId` and `token`) is bound to exactly one computer
(`desktopId`). A phone that pairs N computers holds N independent
credentials, each with its own `phoneId` and `token`; the relay does not link
them by the phone key. A session reaches only its credential's computer:
dispatch, prompts and events go to that computer alone, and a frame aimed at
another one gets `not_found` or `gone`.

- `{type:"mobile.hello", phoneId, token}` → `{type:"mobile.ready"}` (v2 adds
  `accountToken` to the hello and `signedIn`, `paired` to the ready; see
  "The phone's account")
- `{type:"mobile.roster", desktops:[{deviceId, deviceName, panes:[PaneSummary]}]}`
  — a full snapshot on every change. It lists only the credential's
  computer, so `desktops` has 0 or 1 entries. `PaneSummary` is exactly
  `{name, agentKey, status, awaitingKind, workspace}`; the app ignores any
  other field. While a computer is offline its panes arrive with status
  `disconnected`, shown as Offline.
- `{type:"ping"}` every 20 s, answered with `{type:"pong"}`. A connection with no frame for 50 s is treated
  as dead. Reconnects back off from 1 s to 30 s with jitter, and reconnect
  immediately when the app returns to the foreground.
- Removal on the desktop: `{type:"mobile.revoked"}` or close code 4401. The
  app deletes its stored credential and returns to the pairing screen.
  `mobile.revoked` carries no `deviceId`, online or at hello (at hello it
  would reveal which computer a `phoneId` belongs to before
  authentication); the relay closes the socket with 4401 right after it.
  A credential is paired with exactly one computer and each connection
  carries one credential, so the phone applies it to that connection's own
  credential. A phone ignores a `deviceId` if one is present.
- Unpairing on the phone: one credential per computer, so for each paired
  computer the phone sends, on that computer's connection,
  `{type:"mobile.unpair", reqId, deviceId, pairingId, sentAt, sig}`, `sig`
  the phone's Ed25519 signature (its pairing key) over
  `navide/mobile-unpair/v2, reqId, phoneId, deviceId, pairingId, sentAt`
  joined with `\n`. The relay answers `{type:"mobile.unpair.accepted", reqId, deviceId}`
  once it holds the frame; from then on it routes nothing between that phone
  and that computer, and it forwards the frame (stamped with `phoneId`) when
  the computer is online or the next time it connects, keeping it until the
  computer has it. The computer checks `sig` against the phone key it stored
  at pairing and takes the frame only when `pairingId` is the one it made
  for the phone's current pairing (no clock is compared, so a frame from an
  earlier pairing never removes a later one), then removes the phone from
  Accounts → Mobile app and revokes its key; anything else changes nothing.
  Either way it answers the relay with `mobile.unpair.ack {phoneId}`; the
  relay sends the frame again on each reconnect until then (kept 30 days).
  After `accepted` the relay ends only that credential, i.e. that one
  computer (a later `hello` with it gets 4401), and closes the connection
  with code 1000, reason `unpaired`, without `mobile.revoked`. The phone's
  other credentials are unaffected.
  The relay sends `accepted` only after the frame is stored for the
  computer, so it is the one signal that the unpair arrived: the phone
  deletes a pending frame only when it receives `mobile.unpair.accepted`
  with that frame's `reqId` and `deviceId`, or when a later `hello` with
  that credential is refused with 4401 (the relay already ended it). A
  closed connection by itself, whatever its code or reason, proves nothing
  (a network drop or a relay restart look the same): the phone keeps the
  frame and sends it again on its next connection. If the relay cannot
  store it, it answers `{type:"error", code:"unavailable", reqId}` and keeps
  the connection and credential as they were; the phone keeps the frame and
  may send it again.
  The phone clears that computer's data right away, whether or not the
  computer is online. If the phone has no connection, it keeps only what it
  needs to send the frame (credential and the signed frame) and sends it on
  its next connection, then deletes those too; the app shows the computer as
  removed meanwhile.

## Version handshake

The phone apps (iOS and Android, one shared version from 1.0.0) ship on their
own schedule; the computer side ships with desktop Navide. Compatibility is
decided by one integer; the version string is read only when a computer sends
no integer (see "How the phone compares").

- `mobileProtocol`: an integer the computer side raises whenever a phone
  needs something new from it. No release sent `1`: desktop Navide 0.2.60 is
  the first to send it, with `2`. It is not this document's "v1"/"v2", which name feature sets.
- `navideVersion`: the desktop Navide version, e.g. `"0.2.60"`. Shown to the
  user, and compared only when `mobileProtocol` is missing. It is the `clientVersion` the computer already
  sends in `auth.hello`, under the name the phone sees.

What each `mobileProtocol` value says about the computer:

| Value | Meaning |
|-------|---------|
| `1` | It handles the phone's frames. Confirmation cards and settings may still travel unsealed. |
| `2` | As `1`, and confirmation cards and settings are sealed as in "Sealed cards and settings": their content is never sent in the clear. |

A phone that takes cards and settings only sealed can tell by `2` that this
computer has them for it. App 1.0.0 asks for the computer's settings only from
`2` on; below that, or without this value, it does not ask, and says that Navide on the computer needs
an update for them. It also needs `2` in the QR code to pair (`p` in "Pairing");
everywhere else it asks for at least `1`.

Where they travel:

- The computer: `auth.hello` keeps its `clientVersion` (sent since 0.2.20;
  the relay keeps the last value when a later hello lacks it) and adds
  `mobileProtocol`, an integer 1–1000. A malformed value counts as absent
  (dropped, the connection is not refused). Unlike `clientVersion`, a hello
  without `mobileProtocol` clears the stored value: a computer moved back to
  a version before 0.2.60 must not still look like it supports any, and every
  version that knows the field sends it on every hello.
- Session: the relay builds `mobile.roster` itself and adds both, when it has
  them, to each computer's entry:
  `desktops:[{deviceId, deviceName, navideVersion?, mobileProtocol?, panes}]`.
  The computer sends nothing new for this.
- Pairing: the relay builds `mobile.pair.approved` itself and adds the
  approving computer's `navideVersion` and `mobileProtocol` the same way.
  Neither is covered by `signature`: a relay that changes them can only make
  the phone show or hide the notice below, nothing more.
- The phone: `mobile.hello` may carry `appVersion` (e.g. `"1.0.0"`, checked
  like `clientVersion`) and `mobileProtocol` (the value it was built for,
  checked as above); malformed values are dropped. The relay stores them for
  the phone and tells its computer with
  `{type:"mobile.phone.version", phoneId, appVersion?, mobileProtocol?}` when
  the phone connects and when the values change, and again for each online
  phone when a computer reconnects (as for `mobile.phone.locale`). Each row of
  `mobile.devices.list` also carries the phone's last `appVersion` and
  `mobileProtocol`, so a computer can show them while the phone is offline.
  This is for display only: computers never refuse an older phone. Not
  provided yet: desktops ignore `mobile.phone.version` and show no app version.

How the phone compares:

- Each app build has a constant `MIN_MOBILE_PROTOCOL` (1 for app 1.0.0) and
  the minimum desktop version (`"0.2.60"`, the first that sends the field).
- A computer is too old when its `mobileProtocol` is lower than
  `MIN_MOBILE_PROTOCOL`, or when it has none and its `navideVersion` is lower
  than the minimum desktop version. 0.2.59 has the phone frames but sends
  confirmation cards and settings unsealed and does not send the field: it is
  too old, and its QR code has no `p`. With neither value, or a version that
  cannot be read, the computer is not too old either: only what is sure to
  fail is refused. The one
  exception is a computer that is offline in the roster (status
  `disconnected`) with no `mobileProtocol`: the relay may simply not have
  seen it since it learned the field, so the phone shows it as offline only
  and decides when it next comes online. The relay keeps the stored value
  across restarts.
- A higher value than the phone knows is fine: the computer side stays
  compatible with every `mobileProtocol` it ever shipped.
- At pairing, a too-old computer's approval is not stored: the phone sends
  nothing more, discards `token`, and tells the user to update Navide on the
  computer and scan again.
- In a session, a too-old computer stays paired and the phone shows, for
  that computer only, that it needs an update. Until then the phone does not
  send it work, prompt answers, setting changes or share-link requests.
  Desktops before 0.2.59 have no code that handles these frames, so they
  would fail silently; the phone says so plainly instead. App 1.0.0 is the
  first release, so no phone in use loses a computer it was paired with.
  Viewing goes on as before (roster, pane status), and removing the computer
  (`mobile.unpair`) always works, so an old computer can still be removed.
  Agent widgets are not affected: they come through the phone's Navide Cloud
  account, not through that computer.
- The phone decides again on every `mobile.pair.approved` and every
  `mobile.roster`; once a roster shows a computer that is not too old, the
  notice goes away by itself. A pairing refused as too old is not retried:
  the user scans again after updating.
- The notice says what to do ("Update Navide on your computer", naming the
  minimum desktop version), never the field names or numbers above.

## v2 (in progress)

All times are integer milliseconds since the epoch. All frames below need a
session (`mobile.hello` answered by `mobile.ready`). `sha256hex(x)` is the
lowercase hex SHA-256 of the UTF-8 bytes of `x` (of the empty string when `x`
is absent). Signatures are Ed25519 by the phone's pairing key, base64url, over
the UTF-8 bytes of the newline-joined string shown; the desktop verifies them
with the key it stored when it trusted the phone.

### Approval signature v2

`mobile.pair.approved` may carry `signatureVersion: 2` and `expiresAt`. The
signature then covers
`"navide/mobile-approval/v2\n<desktopId>\n<phoneId>\n<phoneKey>\n<phoneNonce>\n<expiresAt>"`.
The phone checks that `phoneId` is the one in the frame and that `expiresAt`
has not passed. v1 approvals stay accepted for now.

### Dispatch (A3)

Phone → `{type:"mobile.dispatch", msgKey, deviceId, workspace, paneName, text, mode, sentAt, sig}`
with `mode` `"queue"` or `"interrupt"`, `text` at most 64 KiB, and `sig` over
`navide/mobile-dispatch/v1, msgKey, phoneId, deviceId, workspace, paneName, mode, sentAt, sha256hex(text)`.

Replies: `{type:"mobile.dispatch.result", msgKey, state, reason?}` with `state`
`pending` (sent first), then one of `delivered`, `queued`, `failed`,
`rejected`. Reasons the phone knows: `not_found`, `ambiguous`, `stale`,
`replay`, `bad_signature`, `busy`. Errors: `{type:"error", code, msgKey}` with
`code` `desktop_offline`, `not_found`, `rate_limited` or `bad_request`.
`{type:"mobile.dispatch.get", msgKey}` asks for the latest result again.

After a restart, the phone asks once about every message it still shows as
sending: `{type:"mobile.dispatch.status", reqId, deviceId, msgKeys:[msgKey]}`
(1–50 keys) → `{type:"mobile.dispatch.statuses", reqId, deviceId,
items:[{msgKey, state, reason?}]}` with `state` `delivered`, `queued`,
`failed` (with the reason), `rejected` or `unknown` (the computer has no record
of it, or it was not sent by this phone). The states are the computer's own
delivery record for the message. The phone shows the state it gets; only
`unknown`, or `desktop_offline`, makes it "not sure it arrived".

### Prompts and approvals (A5)

`{type:"mobile.prompt", deviceId, workspace, paneName, promptId, kind, title, body, options:[{id,label}], allowText, multiSelect, allowKeys}`
— `kind` `"permission"` or `"question"`; while Guard and its masking are both on,
the text has common forms of secrets masked (not every kind is recognized) and
share links cut; a missing flag means false. `multiSelect`: the options are checkboxes (pick one or more,
then send). `allowKeys`: the phone may send raw keys when no option fits. All
open prompts are sent again after `mobile.ready`.
`{type:"mobile.prompt.cleared", deviceId, promptId}` removes one.

Phone → `{type:"mobile.prompt.answer", deviceId, promptId, choice, optionIds?, text?, keys?, sentAt, sig}`:

| `choice`  | carries | allowed when |
|-----------|---------|--------------|
| `option`  | `optionIds` with exactly one offered id | always |
| `options` | `optionIds`, 0–10 distinct offered ids, and `text` for the free-text row when `allowText`; at least one of the two | `multiSelect` |
| `text`    | `text` | `allowText` |
| `keys`    | `keys`, 1–32 tokens: `Up` `Down` `Left` `Right` `Enter` `Tab` `Space` `Escape` `Backspace`, or one printable character | `allowKeys` |

`sig` is over
`navide/mobile-answer/v2, promptId, phoneId, deviceId, choice, optionIds joined by ",", sentAt, sha256hex(payloadText), promptDigest`
where `payloadText` is `text` for `text` and `options` (empty when absent), the
keys joined by single spaces for `keys`, and empty otherwise, and
`promptDigest = sha256hex(title + "\n" + body + "\n" + options.map(id + "\t" + label).join("\n") + "\n" + flags)`
with `flags` the three characters for `multiSelect`, `allowText`, `allowKeys`
(`"1"` or `"0"` each). The desktop rebuilds the digest from the prompt it
published and refuses an answer to anything else.

When the prompt carries `card` or `moreOptions`, the digest input gains a
suffix before hashing: input + `"\ncard/v1\n"` + enc(title) enc(reason)
enc(destination) enc(warning.tone) enc(warning.text), notes as a list of
enc(note), enc(allowLabel) enc(rejectLabel), destructive, moreOptions as a list of
enc(id) enc(label), then enc(subject). A prompt with neither keeps the digest above
byte for byte. The computer keeps the card exactly as sent to each phone and
rebuilds the digest from that copy.

`card.subject` is the command or dialog text the card summarises. Every card
text is masked with the same function as the prompt body (common forms of
secrets, while Guard and its masking are both on; not every kind is recognized) before it is sent and before the digest
is taken. The phone drops the card and shows the plain
prompt unless the normalized subject is contained in the normalized body;
normalizing strips box-drawing characters (U+2500–U+257F) and whitespace from
both ends of each line, then collapses every whitespace run to one space.
The first line of the body is always shown; the rest opens with "Show full
command", open from the start when the warning tone is `danger`.

Display fields are bound with a length-prefixed encoding, so no field can
spill into the next: `enc(s)` is the UTF-8 byte length of `s` in decimal,
`":"`, then the bytes (`"0:"` for an empty string, `"-"` for a field that was
not sent); a boolean is `"1"` or `"0"` (not sent = `"0"`); a list is its
count in decimal, `":"`, then its items. Nothing separates the encoded fields.

Vector. Base prompt: title `Run this command?`, body
`curl -F file=@report.xlsx https://files.example.com/upload`, options
`yes`/`Yes`, `always`/`Yes, and don't ask again`, `no`/`No`, flags `000`;
digest `fc8bb5efa4c78007f7feea0452f742aa8a6810396b53e1c671ad97a9b53b3269`.
With card {title `允許 lead 上傳檔案？`, reason `""`, destination
`https://example.test/u`, warning {tone `danger`, text
`會把你電腦上的檔案傳到外部網站`}, notes `[]`, allowLabel `允許上傳（只這次）`,
rejectLabel `不要上傳`, destructive false, subject equal to the body} and
moreOptions [{id `2`, label `這個專案不再問`}], the suffix is
`\ncard/v1\n27:允許 lead 上傳檔案？0:22:https://example.test/u6:danger45:會把你電腦上的檔案傳到外部網站0:27:允許上傳（只這次）12:不要上傳01:1:221:這個專案不再問58:curl -F file=@report.xlsx https://files.example.com/upload`
and the digest
`003e17d9b590224eaa0662f73941f4b1fdb3b3c9c5f3d8923fd482133b7107b1`.

The computer sends `card` only when the prompt goes sealed (the relay never
sees it) or the relay's `auth.hello` reply on that connection said
`promptCard: 1` (an older relay drops a plain `card`), and only when the
prompt with it still fits the sealed size limit; at most 10 `notes`, and only
for a permission prompt whose options are
`y` first and `n` last (the allow and the refusal; a prompt the phone may
only refuse has none), and `moreOptions` only with a card, each id one of
the prompt's options. A prompt without a card has neither key, so its frame
and digest are as before. The desktop card's `dialog` is not sent.

Reply: `{type:"mobile.prompt.answer.result", promptId, state, reason?}` with
`state` `delivered`, `gone`, `rejected` (reasons include `stale`, `replay`,
`changed`, `bad_signature`) or `desktop_offline`. A malformed answer gets
`{type:"error", code:"bad_request", promptId}`.

### Replies from a pane

When a pane answers something this phone sent it:
`{type:"mobile.reply", deviceId, workspace, paneName, replyId, inReplyTo, text, at}`
(`inReplyTo` is the dispatch `msgKey`, or empty). Replies that arrive while the
phone is offline are pushed and sent after the next `mobile.ready`.
The phone answers every `mobile.reply` with `{type:"mobile.reply.ack", replyId}`,
including one it already has: a reply is kept and sent again after each
`mobile.ready` until it is acknowledged (and pushed if not acknowledged within
60 s), so the phone keeps only one copy per `replyId`. The ack has no answer; one
without a `replyId` gets `{type:"error", code:"bad_request"}`.

### Quota and recent work

`{type:"mobile.quota", deviceId, items:[{agentKey, label, percent, resetsAt}]}`
(`percent` 0–100 used, `resetsAt` ms or null), after `mobile.ready` and on change.
Not provided yet: no desktop sends its quota, so this frame does not arrive.

`{type:"mobile.event", event}` and `{type:"mobile.events.list"}` →
`{type:"mobile.events", events:[…]}`, each event
`{id, deviceId, workspace, paneName, kind:"completed"|"failed", at, title}`.

### Push

`{type:"mobile.push.register", pushToken, platform:"ios"|"android"}` →
`{type:"mobile.push.registered"}`. A push carries the pane name, the kind of
event, the workspace name and the device id, in `data`:
`{kind:"awaiting"|"completed"|"dispatch"|"reply", awaitingKind?, eventKind?, state?, deviceId, workspace, paneName}`.
A new confirmation card (Settings) is pushed once with `data` `{kind:"confirm", deviceId}` only.
`mobile.push.register` may carry `locale` (`"zh-TW"` or `"en-US"`) for the push text.

## End-to-end encryption (v1)

Prompts (`mobile.prompt`), replies (`mobile.reply`), dispatches
(`mobile.dispatch`) and prompt answers (`mobile.prompt.answer`) carry their
content sealed end to end; the relay sees the routing fields and the
ciphertext length only. The full rules are in plan 0-2-59_56ea32 (sections 1,
2 and 5); `apps/docs/mobile/vectors/mobile-e2e-v1.json` and
`mobile-mask-v1.json` are the byte-for-byte reference every side runs.

- **Keys.** Each phone has one dedicated X25519 "E2E key", kept in the main
  app only, and sends `e2e:1, encKey, encKeyAt, encKeySig` on every
  `mobile.hello`; `encKeySig` is the pairing's `phoneKey` over
  `navide/mobile-e2e/v1/enc-key/phone\n{deviceId}\n{phoneId}\n{encKey}\n{encKeyAt}`.
  The relay forwards a checked change as
  `{type:"mobile.phone.encKey", phoneId, e2e, encKey, encKeyAt, encKeySig}`.
  The computer's E2E key is its device X25519 key; `auth.hello` carries
  `mobileE2e:1` and every connection sends
  `mobile.desktop.encKey.publish {encKey, encKeyAt, sig}` (signing key, over
  `navide/mobile-e2e/v1/enc-key/desktop\n{deviceId}\n{encKey}\n{encKeyAt}`).
  To a server that did not say `mobileE2e:1`, or that answers `UNKNOWN_TYPE`,
  the computer sends no prompt and no reply.
- **Pinning.** Once a side has checked the other's key it is `e2ePinned`:
  plaintext from that peer is refused (`plaintext_downgrade`) and a missing
  or bad key update keeps the pinned key. A new key needs a strictly later
  `encKeyAt`.
- **Seal.** `e2e: {v:1, kid, epk, nonce, ct, sig?}`: a one-time X25519 key,
  HKDF-SHA256 (salt `epk‖recipient encKey`, info
  `navide/mobile-e2e/v1/key/{d2p|p2d}\n{kind}`), AES-256-GCM over the inner
  JSON with a ten-line AAD, and an Ed25519 signature: in `e2e.sig` from the
  computer (d2p), in the frame's own `sig` from the phone (p2d).
- **Inner JSON.** prompt `{title, body, options, allowText, multiSelect,
  allowKeys, card?, moreOptions?}` (everything a prompt carries except
  `promptId`, `workspace`, `paneName`, `kind`; a plaintext field of the same
  name beside `e2e` is ignored); reply and dispatch `{text}`; answer
  `{choice, optionIds?, text?, keys?, promptDigest}`.
- **Clock.** A frame whose `at` (`sentAt`) is more than 10 minutes past the
  recipient's clock is refused as `bad_signature`; within that it is taken,
  and its replay entry is kept from `max(now, at)`.
- **Publishing.** `mobile.prompt.publish` becomes `{promptId, workspace,
  paneName, kind, at, e2e:{phoneId: …}}`, with a copy for each phone that has a
  pinned key; a phone without one gets nothing, and with no such phone nothing
  is sent. `mobile.reply.publish` carries `e2e` instead of `text`. The computer
  never sends the plaintext formats above, and refuses a plaintext dispatch or
  answer with `e2e_required`.
  While Guard and its masking are both on, common forms of secrets in the text
  are masked (`mobile-mask-v1.json`; not every kind is recognized); then it is
  cut, then sealed.
- **New reasons.** `e2e_stale_key` (unknown `kid`: resend once under the same
  `msgKey` or `promptId`), `e2e_open_failed`, `e2e_required` (from 0.2.60),
  `plaintext_downgrade`.

### Sealed cards and settings

Confirmation cards and settings use the same seal, keys and pinning. Byte for
byte: `apps/docs/mobile/vectors/mobile-e2e-settings-v1.json`. A frame's kind
is its `type` without `mobile.`; `e2e` holds one copy, for one phone.

| Kind | Beside `e2e` | Inner JSON |
|------|--------------|------------|
| `confirm` | `confirmId, expiresAt, phoneId, at` | `title, body, items`, and when the card has them `selectable, destructive, noticeOnly` and the confirm-wording fields |
| `confirm.answer.result` | `phoneId, reqId, at` | `confirmId?, state, reason?, sealed?`; how a card ended: `confirmId, state, reason, pad` |
| `settings.catalog` | `deviceId, phoneId, reqId, at` | `rev, sections`, or `error` alone |
| `settings.values` | `deviceId, phoneId, reqId, at` | `rev, items`, or `error` alone |
| `settings.changed` | `deviceId, phoneId, at` | `rev, items` |
| `settings.set.result` | `phoneId, reqId, at` | `state, value?, confirmId?, reason?, message?` |
| `settings.action.result` | `phoneId, reqId, at` | `state, confirmId?, reason?, message?, sealed?` |
| `confirm.answer` | `reqId, deviceId, sentAt, sig` | `confirmId, decision, confirmDigest, selected?` |
| `settings.get` | `reqId, deviceId, sentAt, sig` | `ids` |
| `settings.set` | `reqId, deviceId, sentAt, sig` | `id, rowId, valueJson` |
| `settings.action` | `reqId, deviceId, sentAt, sig` | `actionId, rowId, argsJson` |

The frames shown in "Settings (v2)" below list both parts together; on the
wire they are split as in this table. `mobile.settings.list` carries no
content and stays as it is. The relay takes `phoneId` off what it hands a
phone and adds `phoneId`, sometimes `locale`, to what it hands the computer.

How a card ended is content. The computer first sends it sealed, as a
`mobile.confirm.answer.result` whose `reqId` is the card's `confirmId` and
whose sealed part is `{confirmId, state: "cleared", reason, pad}`: `reason` is
`approved`, `rejected`, `expired` or `decided_elsewhere`, and `pad` is spaces
that bring `reason` and `pad` to 17 characters together, so that the length
does not tell them apart. Then it sends `mobile.confirm.cleared` with
`confirmId` alone, which takes the card off the relay. The second goes out
even when the first could not be sealed or sent; the outcome is never sent in
the clear. A phone ignores an `outcome` on `mobile.confirm.cleared`. It takes
the two in either order, and without the sealed one it says that it is not
sure how the card ended.

- **AAD.** The usual ten lines. The id line is `confirmId` for `confirm`, `""`
  for `settings.changed` and `reqId` otherwise; workspace and pane name are
  `""`; the last line is `expiresAt` in decimal for `confirm`, else `""`.
- **Plaintext beside it.** Any inner field of its kind (or the former `body`
  and `sig` of a view) next to `e2e` refuses the frame with
  `plaintext_downgrade`. Other unknown fields are ignored.
- **Sizes.** The inner JSON is at most 190 KiB for the catalog and 11 KiB for
  the rest. A catalog or values over it answers `{error:"too_large"}`; a
  result keeps its true `state` and leaves out `value` and `message` (the
  phone then shows the value it sent); a card stays on the computer, and one
  the phone itself asked for is `refused` with `failed`; a change is split,
  each frame with a higher `rev` of its own.
- **One card per phone.** Every phone gets its own `confirmId`. When one phone
  decides, its card is cleared with the outcome and the others' with
  `decided_elsewhere`. A phone ignores a `cleared` for a `confirmId` it does
  not know. After a reconnect or a new phone key the open cards are sealed and
  sent again under the same `confirmId`; a phone whose key comes late gets a
  card for each request still waiting.
- **No key.** To a phone without a pinned key, or through a server without
  `mobileE2e:1`, no card and no change is sent. A request it waits on is not
  carried out and is answered unsealed, by a code alone:
  `{type, deviceId, reqId, state:"refused", reason}` for the results and
  `{type, deviceId, reqId, error}` for the views, with `e2e_required` or
  `plaintext_downgrade`. The relay can forge this answer, even after the
  computer did what was asked, so the phone never shows it as "not done",
  never sends again by itself, and lets a sealed answer to the same `reqId`
  replace it.
- **Checks on the computer.** Sealed at all, format, `kid`, signature, opening;
  then the fields; for an answer, the card (`gone`), its phone
  (`bad_signature`), `selected` and `confirmDigest` (`changed`); then the
  clock and the replay key. `settings.get` changes nothing: its clock is
  checked, a repeat is not. A failure is answered sealed: `state:"refused"`
  and `reason`, or `error` for a view. An answer that did not open is refused
  without a `confirmId`; the phone matches it by `reqId`. On
  `e2e_stale_key` the phone seals again and resends once under the same
  `reqId`.

## Settings (v2)

The phone shows the computer's settings in the order of its Settings window and
changes the ones marked writable. A paired phone is the user in person and is
decided like the user's own private chat: the computer applies, asks on a
card, or refuses exactly as it would for that chat, and adds no rules of its
own. Settings that only the computer may change arrive read-only.

Phone-local preferences (appearance, app language, notification kinds, sound,
vibration, text size, reading replies aloud) stay on the phone and have no
frames. `mobile.hello` carries the app language as `locale`, a BCP 47 tag of
at most 35 characters (the system language as the OS reports it, e.g.
`"zh-Hant-TW"`, or the language picked in the app); a changed language means a
new `hello`. The computer maps it to one of its languages (`zh-Hant`, `zh-TW`
and `zh-HK` → `zh-TW`; `zh-Hans` and `zh-CN` → `zh-CN`; otherwise the language
subtag) and words every label in it, falling back to its own display language,
then `en-US`.

All frames need a session and name the computer by `deviceId` (from
`mobile.roster`). Phone → desktop frames carry `reqId` (1–64 characters, new
for every frame); the answer echoes it. Any of them may be answered with
`{type:"error", code, reqId}`, `code` one of `desktop_offline`,
`rate_limited`, `bad_request`.

### Catalog

`{type:"mobile.settings.list", reqId, deviceId}` →
`{type:"mobile.settings.catalog", reqId, deviceId, rev, sections:[Section]}`

- `Section` `{id, label, groups:[{id, label, items:[Item]}]}`. Sections and
  groups come in the Settings window's order; one with nothing for the phone
  is left out. `id`s are the window's (table below).
- `Item` `{id, label, help?, type, value, writable, tier, …}`. `help` is the
  row's own hint, when the window has one. `tier` is `"a"` (applied at once),
  `"b"` (asked on a card) or `"c"` (read-only). `writable` false means no
  frame changes it; the phone shows it greyed, without a reason line.
- `type` and the fields it adds:

| `type`   | value | extra fields |
|----------|-------|--------------|
| `bool`   | `true`/`false` | |
| `enum`   | a string | `options:[{value, label}]` |
| `int`    | integer or `null` | `min`, `max`, `unit?`, `nullable?` |
| `limit`  | integer or one of `words` | `min`, `max`, `unit?`, `words:[{value, label}]` |
| `text`   | string | `maxLength` |
| `color`  | a palette key | `options:[{value, label, hex}]` |
| `state`  | a string to show | (always read-only: on/off, connected…) |
| `action` | — | `confirmText?` (shown before sending), `actionId`, `destructive?` |
| `list`   | — | `rows:[Row]`, `reorder` (bool), `fields:[Item]` per row |

`Row` is `{rowId, label, detail?, values:{fieldId: value}, actions:[{actionId, label, confirmText?, destructive?}]}`
(`confirmText` is shown before an action that needs confirming, such as
deleting an account). `destructive: true`, on an `action` item or a row's
action, asks the phone to show it in the warning colour (red); it is sent
only when true, and absent means false, so a phone that ignores it shows the
row as before. A field of a row is set with `id` `"<listId>.<fieldId>"`
and its `rowId`; the list's own `id` with `rowId` `""` sets the row order. `unit` is one of `minutes`,
`hours`, `seconds`, `days`, `ms`, `MB`, `GB`; the phone formats it.
`value` is `null` for `action` and `list`, and for the `fields` of a list:
each row's values are in its `values`, keyed by the field's own `id` (without
the list's prefix).

While Guard and its masking are both on, credentials and share links in names, titles and
descriptions are masked; ids, option values and model names are not. A name
that comes back with the mask (or a cut link) still in it is refused with
`invalid_value`, whatever Guard says by then, so the real one is never lost.

`{type:"mobile.settings.get", reqId, deviceId, ids:[id]}` →
`{type:"mobile.settings.values", reqId, deviceId, rev, items:[{id, value, writable, rows?}]}`
re-reads some items (at most 50 ids).

The computer pushes
`{type:"mobile.settings.changed", deviceId, rev, items:[{id, value, writable, rows?}]}`
whenever a value changes anywhere (the window, an agent, another phone).
`rev` increases with every change; a phone that sees a gap, or reconnects,
sends `mobile.settings.list` again. The catalog is not pushed unasked.

### Views

`mobile.settings.catalog`, `mobile.settings.values` and
`mobile.settings.changed` are sealed for the phone that receives them (see
"Sealed cards and settings"), so what the phone shows comes from this computer
and no other. `rev` never goes back, across restarts of the computer too (it
is at least the computer's clock in milliseconds).

The phone drops a view that does not open. It takes a catalog or values only
as the answer to a `reqId` it is still waiting for, and a `changed` only when
its `rev` is higher than any `rev` it has taken from that computer. Labels,
`confirmText`, options and read-only state are shown only from an opened view;
when there is none at hand the settings of that computer are not shown, only
"Can't confirm this computer's settings" (zh-TW
「無法確認這台電腦的設定內容」). The key is the one the phone pinned when it
paired, never one sent later.

### Changing a setting

Phone → `{type:"mobile.settings.set", reqId, deviceId, id, rowId, valueJson, sentAt}`

- `valueJson` is the new value as JSON text (`true`, `30`, `"auto"`,
  `null`, `["r2","r1"]` for a new row order); `rowId` is `""` outside a list.
  Examples: `{id:"cli_profiles.label", rowId:"r1", valueJson:"\"Work\""}` renames
  row r1; `{id:"cli_profiles", rowId:"", valueJson:"[\"r2\",\"r1\"]"}` reorders.

Reply: `{type:"mobile.settings.set.result", reqId, state, value?, confirmId?, reason?}`

| `state` | meaning |
|---------|---------|
| `applied` | written; `value` is what is now in force |
| `unchanged` | it already had that value |
| `needs_confirm` | a card (`confirmId`) was sent to this phone; nothing changed yet |
| `refused` | not written; `reason` below |

Reasons: `read_only`, `unknown`, `invalid_value`, `blocked` (the user's own
security settings refused it), `no_window` (needs the Navide window open on
the computer), `stale`, `replay`, `bad_signature`, `failed`.

Tier rules (the computer's, unchanged): tier `a` is applied at once; a tier
`b` change toward the safer end (a lower cap, a switch turned off where off is
safer, a longer retention) counts as tier `a`; any other tier `b` change gets a
confirmation card; tier `c` is refused with `read_only`. Every applied change
appears in the window's change history and can be undone there.

### Actions

Phone → `{type:"mobile.settings.action", reqId, deviceId, actionId, rowId, argsJson, sentAt}`
(`argsJson` `"{}"` unless the action says otherwise).

Reply: `{type:"mobile.settings.action.result", reqId, state, confirmId?, reason?, message?}`
with `state` `done`, `started` (a result follows as `mobile.settings.changed`),
`needs_confirm` or `refused` (reasons as above). `message` is a short line
for the user, already worded (e.g. "Up to date").

### Creating a share link

In the group that holds the share list (`share.links`), an `action` item
with `id` and `actionId` `share.create` (tier `b`) carries
`choices:[{value, label, kind, modifiedAt}]` (`modifiedAt` in ms since
1970): the recent files the window's
share feature already allows (plans, reports and the like), with title, kind
and modification time only, never content. Its `argsJson` is
`{"target":<a choice's value>,"replyKey":"<base64url X25519 public key>"}`.
`replyKey` is a key pair the phone makes for this one request; being in
`argsJson`, it is sealed and signed with it.

The link holds the key that opens the share, so it never crosses the relay
in the clear. The frame that reports the link made (`action.result` with
`done`, or `mobile.confirm.answer.result` when it needed a card) carries
`sealed:{epk, nonce, ct}` (base64url) instead of a URL:

- the computer makes a one-time X25519 key pair (`epk` its public half) and
  computes `shared = X25519(its private key, replyKey)`;
- `key = HKDF-SHA256(ikm=shared, salt=epk ‖ replyKey, info, 32 bytes)` with
  `info = "navide/mobile-share-url/v1\n" + reqId + "\n" + phoneId + "\n" + deviceId`
  (UTF-8; `reqId` is the action's);
- `ct = AES-256-GCM(key, nonce (12 random bytes), url as UTF-8, aad = info)`,
  the ciphertext followed by the 16-byte tag.

`reqId` is always the `mobile.settings.action`'s, also when the link comes
back in `mobile.confirm.answer.result`; the phone finds that request (and its
private key) by the `confirmId` the action's result gave it.

`sealed` also carries `sig`, the computer's Ed25519 signature (pairing key,
base64url) over
`navide/mobile-share-sealed/v1, deviceId, phoneId, reqId, replyKey, epk, nonce, sha256hex(ct)`
joined with `\n` (`epk` and `nonce` as base64url text, `ct` hashed as raw
bytes): `replyKey` is public, so without it a relay could seal a link of its
own. The phone verifies `sig` with the key it pinned when pairing, then
opens `ct`, then keeps the link only if it is `https://share.navide.dev/s/…`
(scheme `https`, host exactly `share.navide.dev`, path starting `/s/`);
anything else is dropped and not shown.

Both private keys are dropped after use; the phone keeps its own only until
the result arrives or the card expires. "Copy link" is a row of its own
under "Create share link" (tapping the row copies), shown only after the
link passed every check above.

### Confirmation cards

A card is what the user's private chat would get with buttons:
`{type:"mobile.confirm", deviceId, confirmId, title, body, items:[{id, label}], expiresAt}`.
`items` are the changes, each worded as `Setting: old → new`. All open cards are
sent again after `mobile.ready`; `{type:"mobile.confirm.cleared", deviceId, confirmId}`
removes one; how it ended comes sealed before it ("Sealed cards and settings" above).
A card can be decided in the window on the computer too; the first decision wins.
Each time the computer's link to the server comes back, it sends every card
still open again under the same `confirmId`, and a card for each request filed
while it was away; decided and expired ones are not sent. The phone keeps one
card per `confirmId`: a card it already has replaces itself, never a second.

Two kinds of card share this frame, told apart by `confirmId`:

- **Settings cards** (a phone's own change, or an agent's settings request):
  `confirmId` is base64url and never contains `:`.
- **Change cards** (an agent's change request, the one the window and
  Telegram show with Approve and Decline): `confirmId` starts with `gate:`.
  `title`, `body` and the items are the window card's words in the phone's
  language (`body` is the lines above and below the items, joined with
  `\n`); each item is `{id:"i0"|"i1"|…, label}`, the label the item's lines
  joined with `\n`. Every trusted phone with a key gets its own; when they
  reported different languages (`mobile.phone.locale`), each in its own
  language. An answer counts only on the card its phone was sent. A card that
  changes what the computer trusts (pairing, devices, keys…), one kept to the
  window, one kept to a direct chat, and one with more than 40 items are not
  sent; they stay in the window and the chat. While Guard and its
  masking are both on, share links in the words are cut and common forms of
  secrets are masked before sending; not every kind is recognized. Secrets in
  what a setting changes from and to are masked whatever Guard says.
  When the request is decided in the window or in a chat, the phones are told
  `decided_elsewhere` (sealed, then `mobile.confirm.cleared`), or `expired`
  when it lapsed. A change card with more than one item carries `selectable:true`:
  the phone may let the user untick items before approving.

`destructive:true` (either kind of card) marks a card whose approval runs a
catalog action marked `destructive`: a settings card for a phone action such
as `share.revoke_all` or a destructive row action, or a change card whose
request does what one of those actions does (kinds `share.revoke`,
`account.delete`, `channel_bot.remove`, `channel.remove`). The phone shows
Approve in its warning colour. It is sent only when true; every other card is
exactly as before. Like `selectable` and `phoneId` it is display only: it is
not in `confirmDigest` and not in any signed message, so answers and the test
vectors below are the same with or without it.

`noticeOnly:true` (change cards only) marks a request the computer alone
answers (change_gate `NOTICE_ONLY_KINDS`, e.g. a high-risk saved sign-in,
confirmed there with Touch ID or the system password). The phone shows it as
a notice: the words and items, a line saying to confirm on the computer, and
no Approve or Decline; such a card never carries `selectable`. An answer to
it, either decision, is refused with `read_only`. Today every such kind is
also kept to a direct chat, so no such card is sent yet. Display only, like
`destructive`: not in `confirmDigest` or any signed message.

Phone → `{type:"mobile.confirm.answer", reqId, deviceId, confirmId, decision, sentAt, confirmDigest, selected?}`
with `decision` `"approve"` or `"reject"` and
`confirmDigest = sha256hex(title + "\n" + body + "\n" + items.map(id + "\t" + label).join("\n") + "\n" + expiresAt)`.
`expiresAt` is written in decimal milliseconds; with no items the joined part
is empty and both newlines stay (`title\nbody\n\nexpiresAt`).
The computer rebuilds the digest from the card it sent and refuses any other
with `changed`.

When the card carries any of `warning`, `approveLabel`, `rejectLabel`,
`approveLabelTemplate`, `requestedBy` or `destination`, the input gains
`"\nconfirm-wording/v1\n"` + enc(warning.tone) enc(warning.text)
enc(approveLabel) enc(rejectLabel) enc(approveLabelTemplate)
enc(requestedBy) enc(destination) destructive (encoding as for prompts).
`requestedBy` is the localized "{pane} 提出" line, shown as sent; `destination`
comes only with a plugin action confirm. `destructive` alone adds nothing, so
cards from older computers keep their digest. The wording is localized when
sent; the computer stores what it sent to each phone and checks the answer
against that copy, never against freshly generated text.

Vector. Base card: title `Revoke these 2 share links?`, body `""`, items
`i0`/`A`, `i1`/`B`, expiresAt `4102444800000`; digest
`e3c2c7e3c5040f107cc01bc9579eb45f37c0b09acd8cda078da229afb98796e6`. With
warning {tone `danger`, text `拿到連結的人會立刻打不開，撤銷後無法復原`},
approveLabel `撤銷 2 個連結`, rejectLabel `不要撤銷`, approveLabelTemplate
`撤銷 {n} 個連結`, requestedBy `lead 提出`, no destination, destructive true,
the suffix is
`\nconfirm-wording/v1\n6:danger60:拿到連結的人會立刻打不開，撤銷後無法復原18:撤銷 2 個連結12:不要撤銷20:撤銷 {n} 個連結11:lead 提出-1`
and the digest
`6e1ab4ce65086d4b2caba702e39bb6a0776f8dafb77289a32e67b0f49bfcb6b2`.

A change card carries the window card's wording: `approveLabel`,
`rejectLabel`, `approveLabelTemplate` (when the label counts items),
`requestedBy` (when a pane asked), `warning` (when the card has one) and
`destination` (plugin action confirms), each masked like the card's other
words. A field the card has none of is not sent. Settings cards carry none,
so their digest is as before.

`selected` (only on a `selectable` card, only with `"approve"`): the item ids
to carry out, at least one, no repeats, each one of the card's. Left out,
every item is approved. Anything else is refused with `bad_request`.

Reply: `{type:"mobile.confirm.answer.result", reqId, confirmId, state, reason?}`
with `state` `approved`, `rejected`, `gone` (already decided or expired) or
`refused` (`stale`, `replay`, `changed`, `bad_signature`, `bad_request`,
`read_only`: a `noticeOnly` card, answered on the computer alone, or
`failed`: approved, but the change could not be carried out).

### Errors from the computer

`{type:"error", code, reqId}` comes only from the relay (`desktop_offline`,
`rate_limited`, `bad_request`, …). An error found by the computer is carried
in that request's own result frame: `error` with a code, next to the empty or
partial result, e.g. `{type:"mobile.dispatch.statuses", deviceId, reqId,
items:[], error:"bad_request"}`. `mobile.settings.values` for unknown ids has
an empty `items`.

### Checks on every signed frame

As for dispatch and answers: the seal's signature by the phone's pairing key,
`deviceId` this computer, `sentAt` within five minutes of the computer's
clock, and the replay key (`settings:<phoneId>:<reqId>` for set and action,
`confirm:<phoneId>:<confirmId>` for an answer) never seen before. One answer
per card: the replay key is the card, not the request.

### What the phone can change

Section ids and order follow the window's sidebar. Labels are the window's
label keys (`settings.*`, `usage.*`, `channels.*` …) in the phone's language.
"new" = not yet one of the computer's checked settings and must be added with
the tier shown.

**general** (Settings → General)

| Group | Item | Key / call | Tier |
|-------|------|------------|------|
| general-behavior | Account switch when the quota runs out (off/notify/auto) | `quota_failover.set_policy` — new | b |
| | Continue right after a loop switches account | `agentTeam.loopFailoverResume` — new | b |
| | Continue when the quota is back | `agentTeam.quotaResetResume` | b |
| | Pinned panes follow a Claude account switch | `agentTeam.accounts.followSwitch` — new | b |
| | Bring stopped panes back automatically | `agentTeam.paneRescue.auto` | b |
| | Resume sessions after the background service restarts | `agentTeam.autoResumeOnReconnect` — new | b |
| | Resume working panes after restarting Navide | `agentTeam.resumeInterruptedOnLaunch` | b |
| | Quota badge, refresh interval | `agentTeam.usageBadge.enabled`, `.refreshSec` — new | a |
| resource-limits | Reclaim now (action, `confirmText` "Close idle panes now?") | `resources.reclaimNow` | a |
| | Reclaim idle panes / idle CLIs / after | `agentTeam.resources.autoReclaimIdlePanes`, `agentTeam.idleReclaim`, `agentTeam.idleReclaimMinutes` | b |
| | Reclaim when memory is short / minimum idle | `agentTeam.resources.autoReclaim`, `.idleMinutes` | b |
| | Live CLI cap (mode, number) | `agentTeam.resources.maxLiveClisMode`, `.maxLiveClis` | b |
| | Alert when resources are critical | `agentTeam.resources.alerts` | a |
| scheduler | Four limits | `scheduler.settings.*` | b (lower = a) |
| message-log | Keep messages for | `agent_message_log.retention_days` | b (longer = a) |
| pipelines | Four limits | `pipeline.limits.*` | b (lower = a) |

**statusBadges** — each status's name (text) and color, reset one / all:
`agentTeam.statusBadges` — new, a. **appLock** — Lock now (action, a; needs
the window); App Lock's own settings are read-only.

**accounts** — list of CLI accounts. Rename (a, `cli_profiles.rename`),
reorder (a, `cli_profiles.reorder`), new panes use this account's folder (a,
`cli_profiles.set_pane_default`), re-detect quota (action, a, `usage.refresh`),
switch to this account (b, `cli_profiles.set_default`), delete (b, card always,
`cli_profiles.delete`, `destructive: true`). All new to the checked list.

**cliAgents** — list of CLIs: show in menu and order (`agentTeam.cliAgents.*`,
the all-projects default only), default model and effort
(`agentTeam.cliModel.<cli>`), push channels (`pushChannelsDisabled`). New, a.
When projects have their own CLI menu, a read-only `state` item says how many
(e.g. "1 project has its own setting"); the phone never changes a project's
own values.

**agents** — name and color (`agent-team:agent-identities`). New, a. The rest
of the page is not on the phone.

**taskRouting** (Task assignment) — the all-projects table only; a project's
own rows are not on the phone. One group (`taskRouting`, "All projects") with
one `list` item `taskRouting`, tier b (it decides which account spends): one
row per candidate, every category's candidates in order, `rowId`
`"<category>:<candidate>"` (0-based, e.g. `"0:1"`), `label`
"<category> · Choice n", `detail` the category's description on its first
candidate. Fields, all tier b and each asked on a card: `cli` (`enum`, the
CLIs; a new CLI clears that candidate's account, model and effort), `account`
(`enum`, `""` = the CLI's default account, then every account as
"name · CLI"; a candidate takes only its own CLI's), `model` (`text`, at most
200, `""` = default; refused for a CLI that takes no model), `effort` (`enum`,
`""` = vendor default, then every effort any CLI knows; refused when the
candidate's CLI does not know it). `reorder` true, asked on a card: a new
order moves candidates within their category and categories by where their
candidates now come; an order that splits a category is refused
(`invalid_value`). Row actions, tier b on a card: `taskRouting.addPick`
("Add choice", a new candidate right after this one, while the category has
fewer than three) and `taskRouting.removePick` ("Remove", while it has more
than one, `destructive: true`). Adding, renaming or deleting a category is the window's.

**webhooks** — each trigger on/off (`webhook.trigger.enable`). New; on is b,
off is a.

**channels** — connection switch (`channels.set_global_enabled`; on b, off a),
messages per minute (`channels.chat_rate_max`, b, lower = a), each bot on/off
(`channels.set_enabled`; on b, off a), rename (a), remove (b, card always,
`channels.bot.remove`, `destructive: true`), bindings list with unbind (b,
`channels.binding.unbind`, `destructive: true`) and mirror detail (a,
`channels.set_binding_options`).

**sharing** — share links: list, revoke (a, `share.revoke`, `destructive: true`), create (action,
b, `share.create`), revoke all (action, b, `share.revoke_all`, `destructive: true`: always a card
for this phone, worded "Revoke all {count} active share links? This can't be
undone.", no items; approving it revokes every link of the account, as the
window's Revoke All does; `invalid_value` when there is no link, `failed`
when the links cannot be read). The list is empty when the server offers no
share links. A link an agent created is never sent to the phone: its change
card names the document, never the link.

**cross-device** (Navide Cloud) — Sync now (action, a, `sync.now`), connection
(`state`).

**updates** — Check for updates, Download (actions, a), Install and restart
(action, b). All three need the window.

**Read-only (`writable:false`, type `state`)** — Guard on/off and its rules
count, terminal command protection (categories on, e.g. "14/15"), skip
permission prompts (all, and each CLI's own override or "Follow global"),
App Lock on/off and auto-lock, external MCP clients on/off, webhooks
accepting outside calls and how many triggers run unattended, chat allowed
senders and pending pairing requests (counts), credentials and keys (count
only), Navide Cloud sync scope (the sections synced), paired devices (count).
Only a state or a count is ever sent: never a list's contents, a key, a token
or a rule's text. Each sits in the section of the window page that shows it,
so `security` (Guard), `mcp` and `credentials` appear with states only.

**extensions** (Navide Plugins, after `cross-device`) — states only, read
from the window: browser control by agents (On while agents may call
first-party Navide plugin tools and Navide Browser is installed and not
disabled), plugin permissions as counts ("4 installed · 2 with permissions ·
1 with full shell access"; a permission counts only for the installed
version), and whether third-party Navide plugins may run their own programs
(On/Off). No plugin name, shell program or path is sent. When the window
does not answer, each of these rows reads "Unavailable", never Off.

Not on the phone: editor, layout, keybindings, terminal, analyzer, MCP and
skills installs, memory, Navide plugin limits, session archive, experimental,
update channel.

## Agent widgets (v2, draft)

An agent on the computer describes a home-screen widget as data; the phone
draws it with its own native views (WidgetKit on iOS, Glance on Android). The
phone never runs code, loads a URL or opens a web page for a widget. Anything
it does not recognise it leaves out. This section is the widget format and the
envelope it travels in; the frames that carry it, the account store and the
key-value store are written up separately and only refer to this.

The JSON Schema is `widget.schema.json` beside this file; examples are in
`widget-fixtures/valid` and `widget-fixtures/invalid`. Every producer and
renderer checks against both the schema and the limits below.

### Definition

```
{v:1, id, title, layouts:{small?, medium?, lockRect?}, data?, dataRef?, timeline?, tap?}
```

- `v` is the format version, `1`. A phone that knows only lower versions
  draws "Update Navide to show this widget" (zh-TW 「請更新 Navide 才能顯示這個小工具」)
  instead of the layout.
- `id` matches `^[a-z0-9][a-z0-9-]{0,39}$`, unique per account. Publishing
  the same `id` again replaces the widget.
- `title` (1–40 characters) names the widget where the user picks one.
- `layouts` has at least one of `small` (iOS `systemSmall`, Android about 2×2
  cells), `medium` (`systemMedium`, about 4×2) and `lockRect` (iOS
  `accessoryRectangular`; Android has no lock-screen widgets and ignores it).
  Each is a node tree. A size with no layout is not offered for that widget;
  a widget placed at a size it later loses shows "Not available in this size"
  (zh-TW 「這個尺寸沒有可顯示的內容」).
- `data` is any JSON object the layouts bind to.
- `dataRef` is `"kv:<key>"`, `<key>` matching `^[a-z0-9][a-z0-9._/-]{0,63}$`:
  the widget reads its data from that key in the user's cloud key-value store
  and falls back to `data` while nothing has been read.
- `timeline` is up to 24 entries `{at, data}` (`at` in ms, strictly
  increasing). The data in force is that of the last entry whose `at` has
  passed, else the key-value value, else `data`. It lets a widget change on
  its own (countdowns, a day's schedule) while the computer is off.
- `tap` is where the whole widget leads (below); without it, the widget opens
  its own page in the app.

Data replaces, never merges: an update sends the whole `data` object.

### Nodes

Every node is `{type, …}`. An unknown `type` is left out with its children;
an unknown field is ignored. A node whose bound value is missing or of the
wrong type is left out.

| type | fields | notes |
|---|---|---|
| `vstack`, `hstack`, `zstack` | `children` (1–12 nodes), `spacing` `none`/`s`/`m`/`l`, `align` `start`/`center`/`end` | `zstack` children are layered, first at the back |
| `spacer` | — | takes the free space along its stack |
| `divider` | — | thin line across its stack |
| `text` | `text` or `bind`, `style`, `color`, `lines` 1–3, `align` | plain text, never turned into links |
| `number` | `value` or `bind`, `format` `plain`/`percent`/`compact`/`duration`, `decimals` 0–2, `unit` (≤ 8 characters), `style`, `color` | `percent` takes 0–1; `duration` takes seconds; formatted in the phone's language |
| `icon` | `name`, `size` `s`/`m`/`l`, `color` | `name` from the icon set below |
| `badge` | `text` or `bind`, `color` | short label in a filled capsule |
| `progress` | `value` or `bind` (0–1, clamped), `variant` `linear`/`circular`, `color` | |
| `gauge` | `value` or `bind`, `min` (default 0), `max` (default 1), `label` (≤ 8 characters), `color` | circular; `min < max` |
| `chart` | `kind` `line`/`bar`, `values` or `bind` (2–30 numbers), `min`, `max`, `color` | axes and labels are not drawn; `min`/`max` default to the data's, except that bars start at 0 unless a value is below it |
| `list` | `bind` (an array), `item` (one node), `max` 1–10 | `item` binds with `@` to the row; rows that do not fit are dropped |

`style` is one of `title`, `headline`, `body`, `caption`, `footnote`, in the
phone's system font at the user's text size. `align` on `text` is
`start`/`center`/`end`.

`color` is a palette name, never a colour value: `default`, `secondary`,
`accent`, `success`, `warning`, `danger`. Each platform maps them to its own
light, dark, tinted (iOS) and dynamic (Android 12+) colours. On the lock
screen every colour draws in the system's single tint.

### Binding

`bind` is a path into the data in force: `$` then up to 6 steps, each
`.name` (`[A-Za-z_][A-Za-z0-9_]{0,39}`) or `[n]` (0–99), e.g.
`$.build.steps[0].label`. Inside a `list` item the root is the row, written
`@` (`@.name`). Nothing else: no expressions, filters or functions.

### Icons

| name | iOS SF Symbol | Android Material Symbol |
|---|---|---|
| `check` | `checkmark.circle` | `check_circle` |
| `cross` | `xmark.circle` | `cancel` |
| `warning` | `exclamationmark.triangle` | `warning` |
| `info` | `info.circle` | `info` |
| `clock` | `clock` | `schedule` |
| `calendar` | `calendar` | `calendar_today` |
| `bolt` | `bolt` | `bolt` |
| `flame` | `flame` | `local_fire_department` |
| `star` | `star` | `star` |
| `heart` | `heart` | `favorite` |
| `bell` | `bell` | `notifications` |
| `chart` | `chart.bar` | `bar_chart` |
| `list` | `list.bullet` | `list` |
| `terminal` | `terminal` | `terminal` |
| `cloud` | `cloud` | `cloud` |
| `download` | `arrow.down.circle` | `download` |
| `upload` | `arrow.up.circle` | `upload` |
| `play` | `play.circle` | `play_circle` |
| `pause` | `pause.circle` | `pause_circle` |
| `stop` | `stop.circle` | `stop_circle` |
| `person` | `person` | `person` |
| `folder` | `folder` | `folder` |
| `cpu` | `cpu` | `memory` |
| `battery` | `battery.75percent` | `battery_5_bar` |

A name outside the set is a validation error at the producer; a phone that
meets one anyway leaves the icon out.

### Tap

`tap` is `{route}`, where `route` is one of:

- `navide://panes`: the panes tab;
- `navide://pane/<paneKey>`: one pane, as the existing widgets open it. The
  paneKey is deviceId, workspace and paneName, each non-empty, joined by NUL
  (`\0`). It is UTF-8 encoded and every byte except ASCII `A-Z a-z 0-9 - . _ ~`
  is percent-encoded (`%XX`), so CJK text, `/` and spaces are encoded too. The
  part after `pane/` must match `(?:[A-Za-z0-9._~-]|%[0-9A-Fa-f]{2}){1,1024}`
  (at most 1024 characters, encoded). The phone decodes it as strict UTF-8 and
  takes it only when it splits into exactly three non-empty parts on NUL with no
  other control character (Unicode category Cc: C0, DEL, C1);
- `navide://notifications`: the notifications tab;
- `navide://widget/<id>`: the widget's own page (title, the computer and
  agent that made it, when it was updated, a Remove button).

Anything else is refused at the producer and treated as absent on the phone.
Taps never run anything on their own; actions that change something are not
in v1.

### Limits

Checked by the computer before it publishes and again by the phone, which
draws nothing for a widget over any of them:

- definition JSON (UTF-8, as sent) at most 32 KiB, `data` at most 16 KiB,
  `timeline` at most 24 entries and 32 KiB;
- per layout at most 50 nodes and 6 levels of nesting;
- strings at most 200 characters (`title` 40, `unit` 8, `label` 8), no
  control characters except `\n`;
- `list` at most 10 rows, `chart` at most 30 values;
- at most 50 widgets held on a phone, whatever the account's quota.

The computer also refuses a definition or data that its credential scan
flags (a key, a token, a password). The refusal codes it gives the agent are
`too_large`, `too_many_nodes`, `too_deep`, `bad_node`, `bad_bind`, `bad_icon`,
`bad_color`, `bad_route`, `secret_found` and `quota_full` (below).

### Quota

Widgets and the key-value store cost nothing in v1: there is no purchase in
the apps and no payment of any kind. Room beyond the free quota will later
come with a Navide Cloud subscription, as one account-wide quota however it
was bought.

Every account has a free quota. Its numbers are settings on the server, not
constants: the computer and the phone read the account's current values from
the server and never build them in, and the server may raise them at any
time. The values at launch:

| setting | at launch |
|---|---|
| stored size: every widget's latest `def` and `data` envelope and every key-value value, counted as ciphertext (`ct`) bytes | 5 MB |
| widgets | 10 |
| writes (publish, data update, remove, key-value write), all writers together | 30 per minute |

A write over any of them is refused and nothing is stored: the computer tells
the agent `quota_full` with `which` one of `storage`, `widgets`, `writes`,
and the user is told on the computer and the phone that the quota is full and
how to get more room. A refused write never deletes or shortens anything:
every widget already stored keeps showing its last content, and a write that
fits goes through as before. A removal always goes through, quota or not.

### Envelope

The relay and the account store carry widgets end-to-end encrypted. `K` is
the account's widget content key (32 bytes, AES-256-GCM), held only on the
user's computers and phones; a phone receives it from a computer it is paired
with, over the paired session.

Widget ids and key-value keys are names an agent chose and may say what a
widget is about, so they never leave the user's devices in the clear. Outside
a ciphertext every one is replaced by its hashed id:

```
hid(name) = base64url(HMAC-SHA256(Kid, name))
Kid       = HKDF-SHA256(K, salt empty, info "navide/widget-id/v1", 32 bytes)
```

where `name` is `widget:<id>` for a widget and `kv:<key>` for a key-value
key. The relay, the account store and the key-value store only ever see
`hid` values, sizes and times.

What a computer publishes, `kind` one of `def`, `data`, `removed`:

```
{wid, ke, kind, rev, nonce, ct}
```

- `wid` is `hid("widget:<id>")` under the `K` of epoch `ke`; the phone
  drops an envelope whose `ke` is not the one it holds (after a rotation it
  first fetches the new `K`, below).
- `rev` never goes back for a widget (at least the publisher's clock in ms);
  the phone ignores a `rev` not higher than the one it holds, and one more
  than 24 hours ahead of its own clock (so no envelope can push a widget's
  `rev` out of reach of every later update). It records a `rev` only for an
  envelope that opened and checked out. A computer never publishes a `rev`
  lower than the newest one the relay holds for that `wid` (it reads it
  first), so a computer whose clock is behind still moves a widget on.
- `ct` is AES-256-GCM under `K` with the 12-byte random `nonce`, over the
  JSON text of `{id, body, by, agent, sig}`, with additional data
  `navide/widget/v1\n<wid>\n<ke>\n<kind>\n<rev>`. `nonce` and `ct` are base64url.
- `id` is the widget id in the clear; the phone drops the envelope unless
  `hid("widget:<id>")` equals `wid`.
- `body` is the definition (`def`), `{data}` (`data`) or `{}` (`removed`),
  as JSON text.
- `by` is the publishing computer's `deviceId`, or `phone:<phoneId>` for a
  removal made on a phone (below); only `removed` may come from a phone.
- `agent` names the pane and CLI that published it, as `<pane> · <cli>`
  (at most 80 characters; `""` when unknown). The computer fills it in from
  the pane that called the tool; an agent cannot set it. The phone shows it on
  the widget's page.
- `sig` is the publisher's Ed25519 signature (its pairing key, base64url) over
  `navide/widget-sig/v1\n<by>\n<wid>\n<ke>\n<kind>\n<rev>\n<sha256hex(body)>\n<agent>`
  (`ke` is signed as well as bound in the additional data, so a signature
  never stands for another epoch's envelope, whoever holds that epoch's `K`).

The phone decrypts, checks `wid` against `id`, checks `sig` with the key it
pinned when it paired with `by` (or the key a rotation certified for that
`ke`, see "Key rotation"), and only then parses `body`. A phone does
not hold other phones' keys: it takes a `removed` envelope from
`phone:<phoneId>` on the strength of `K` alone (it opened under `K` and its
`wid` matches its `id`, which only the account's own devices can make), and a
computer checks its `sig` against the key that phone paired with. Anything
the relay could have made itself (an envelope with no `ct`, or one that does
not open under `K`) is dropped, records no `rev`, and removes nothing.

Apps keep each widget's files in a folder of their own, never beside their
other files: every id that fits the pattern is valid, `kv-values` included. A widget signed
by a computer it has not paired with shows "Pair with this computer to show
this widget" (zh-TW 「請先配對這台電腦才能顯示這個小工具」).

Key-value values written by others (cloud agents, schedules, other systems
with a write token) are sealed to the account's data public key instead: an
X25519 key pair whose private half travels encrypted under `K`.

```
{kid, ke, rev, epk, nonce, ct}
```

`ke` is the epoch of the data key it was sealed to.

- `kid` is `hid("kv:<key>")`. A writer never holds `K`: when the user makes a
  write token on a computer, the computer works out the `kid` of each key the
  token may write and binds them into the token's permission, and hands the
  writer the `kid` values with the data public key. The store refuses a write
  to a `kid` the token does not hold.
- `epk` is a fresh X25519 public key; the AES-256-GCM key is
  HKDF-SHA256(X25519(epk, data private key), salt empty, info
  `navide/widget-kv/v1\n<kid>\n<rev>`), with the same text as additional
  data; `ct` covers the value's JSON text. A value whose `rev` is more than
  24 hours ahead of the phone's clock is ignored.
- The data public key is not secret, so the relay could seal a value too:
  a value is only as trustworthy as the store that hands it over, and
  phones show it as data, never as a layout or a link.
- The phone finds a widget's value by `hid` of its `dataRef`. A writer can
  write but never read, so a value is replaced whole. Values are data, never
  layouts, and are checked against the `data` limits.

`widget.schema.json` describes the definition, which travels only inside
`ct`; it holds the clear `id` and is unchanged by this.

### Frames

Widgets belong to the user's Navide Cloud account, not to one pairing: every
computer and phone of the account publishes into, and reads from, one store
of envelopes. The user signs in to Navide Cloud on the phone itself, and the
phone connects to the relay as that account; which account a phone belongs to
comes from that sign-in, never from the computers it is paired with. A phone
that is not signed in has no widget store: the widget frames below are
refused with `{type:"error", code:"signed_out", reqId}`. Signing in gives the
relay nothing to read: K still comes only from a paired computer of the same
account (below). The relay keeps, per account, the latest `def` and `data`
envelope of each `wid` (a `removed` envelope replaces both and is kept 30
days), the key-value values by `kid`, and an account `cursor` that goes up by
one with every change. It forwards a change at once to every connected
device of the account and pushes the others. It never sees an id, a key, a
title or any content.

#### The phone's account

The phone signs in in one of two ways:

- before `mobile.hello`, in the computer link's envelope:
  `{id, type:"auth.login", payload:{email, password}}` →
  `{type:"auth.login.result", id, ok:true, payload:{memberId, displayName, email, token, tokenId, emailVerified}}`
  or `{type:"auth.login.result", id, ok:false, error:{code, message}}`,
  `code` `AUTH_REJECTED` (a wrong email and a wrong password get the same
  answer) or `RATE_LIMITED`. It goes on the same `/ws` connection before
  `mobile.hello`, or on a separate connection closed afterwards; it is never
  followed by `auth.hello`.
- after a completed `mobile.hello`, as a flat frame:
  `{type:"mobile.account.login", reqId, email, password}` →
  `{type:"mobile.account", reqId, memberId, email, displayName, emailVerified, token, tokenId, sameAccount?}`,
  which binds the connection to the account at once (`sameAccount` as in
  `mobile.ready`, below).

Both give the same kind of token, used as `accountToken` in later hellos.
It keeps `token` in the Keychain (Android Keystore). After a successful
`mobile.account.login` the connection acts as that account at once and gets
`mobile.widgets.quota`; if it was signed in to another account, that
account's token is revoked first. On every reconnect `mobile.hello` carries
the token as `accountToken` (on one connection only, below), and `mobile.ready` carries `signedIn` (`true`
or `false`) and `paired` (`true` or `false`); a bad `accountToken` does not
block the hello, it only gives `signedIn:false`. When `signedIn` is `true`,
`mobile.ready` also carries `sameAccount` (`true` or `false`): whether this
credential's account is the signed-in account. A connection that is not
paired never carries it, and the relay never reveals a `memberId` or email
of the credential's account.

The phone sends `accountToken` in `mobile.hello` on one connection only,
the one that carries widget sync; its other connections send none, since
dispatch, prompts, events and the roster need only the pairing credential.
A connection without an `accountToken` gets no widget grants and is not
affected by signing out.

Which connection carries it: one whose credential has `sameAccount:true`.
`sameAccount` compares the signed-in account with the account the credential
was paired under, fixed at pairing; it never changes when the computer signs
out or signs in to another account. The phone keeps the last `sameAccount`
it saw per credential. When the widget-sync connection gets
`sameAccount:false`, the phone moves `accountToken` to the next credential
whose value is `true` or not yet known, and stops sending it on the first.
One `accountToken` may be used on several `phoneId`s (no relay limit); every
`phoneId` it was used on is marked leaving when it is revoked, so trying
credentials in turn costs a rotation only on sign-out, as before.

A phone that is not paired with any computer (a store reviewer, say) signs
in with `auth.login` on `/ws` (no hello before it, never `auth.hello`), and
on later connections sends `{type:"mobile.hello", accountToken}` without
`phoneId` or `token` → `{type:"mobile.ready", signedIn:true, paired:false}`.
Such a connection may use only `mobile.account.status`, `login`, `logout`,
`delete` and `ping`: widget frames get `not_found`, pairing frames get
`unsupported` (`mobile.pair.redeem` only on a connection that has sent no
`mobile.hello` and has no pairing request pending, see "Pairing"), and an invalid
`accountToken` closes it with 4401. Once paired the phone sends
`{type:"mobile.hello", phoneId, token, accountToken}`.

- `{type:"mobile.account.status", reqId}` →
  `{type:"mobile.account", reqId, memberId, email, displayName, emailVerified}`
  (no `token`, no `tokenId`);
- `{type:"mobile.account.logout", reqId}` →
  `{type:"mobile.account.loggedOut", reqId}`;
- `{type:"mobile.account.delete", reqId, password}` →
  `{type:"mobile.account.deleted", reqId}`. It invalidates every token of
  the account and also deletes the account's widget data; when a paired computer belongs to the same account, the
  relay closes that pairing's connection after the answer.

Every `mobile.account.*` frame needs a completed `mobile.hello`. Errors are
`{type:"error", code, reqId}` with `code` one of `auth_rejected` (wrong
password), `rate_limited`, `signed_out` (`status`, `logout` or `delete`
while not signed in) or `bad_request`. A phone never sends `auth.hello`: it
registers the device as a computer.

A phone may hold several connections at once, one per credential, in the
same account or in different accounts. Two connections on the same
credential are also allowed, and both receive pushes. The relay allows at
most 120 `mobile.hello` per 5 minutes per source address, and 120 frames
per minute per connection, counting phone → relay frames only.

Signing out: a phone signs out only by sending `mobile.account.logout`.
Leaving `accountToken` out of the next hello is not a sign-out (the token
stays valid). Logout revokes that `accountToken` itself and marks every
`phoneId` that used it as leaving; their computers get
`widget.rotate.needed`, which starts a key rotation (see "Key rotation").
Other connections using the same token get `signed_out` on their next frame
that needs the account (widget frames, `mobile.account.*`), with no push. A phone that signs out while
offline clears its widgets and keys at once and keeps the token only as a
pending logout; on its next connection it sends `mobile.hello` with that
`accountToken`, then `mobile.account.logout`, and deletes the token after
`mobile.account.loggedOut` or `signed_out`.

Signing in again on the same connection needs no new `mobile.hello`: after
`mobile.account.login` the connection is signed in, and `status`, `logout` and
`delete` work at once. If the phone signed out and back in to the same
account, it is still leaving, so widget frames get `signed_out` until a
computer commits the next key rotation; the phone then asks for K again with
`mobile.widgetKey.request`.

When that leaving ends: if the phone signed out before a computer sent
`widget.rotate.begin`, it stops being leaving when that rotation commits. The
relay then forwards its `mobile.widgetKey.request` as usual, and the computer
answers it like any phone that is not leaving. If it signed out after
`begin`, that commit does not clear it: it stays leaving until the next
rotation commits. If the relay restarts between `begin` and `commit`, that
commit clears no phone: every phone that was leaving stays leaving until the
next rotation commits. A leaving phone gets no `rotate:<ke>` grant (the commit refuses one
with `BAD_REQUEST {leaving}`), and `mobile.widgetKey.fetch` answers
`not_found`. It gets K back only by sending `mobile.widgetKey.request` itself.
So a phone that gets `signed_out` on a widget frame while
`mobile.account.status` says it is signed in keeps what it has, waits, and
sends the request again on every connection and at most once a minute while
connected. If `mobile.account.status` says `signed_out` too, it is signed out:
it clears its widgets and K, as for a 4401.

All frames below need a session. Phone → relay frames carry `reqId` (1–64
characters, new for every frame) and get `{type:"error", code, reqId}` on
failure, `code` one of `bad_request`, `unavailable` (the relay could not
store it; send it again), `desktop_offline`, `not_found`, `signed_out`,
`auth_rejected`,
`rotating` (a key rotation is under way; see "Key rotation") or `stale_key`
(written for an older key epoch). Every error has this one shape; `stale_key`
adds `ke` and `dataKeyNotice`: `{type:"error", code:"stale_key", reqId, ke,
dataKeyNotice}`. Every error on a phone connection, including `unsupported`
for a pairing frame on a connection that has sent a `mobile.hello` or has a
pairing request pending, carries the `reqId` of the
frame it answers; only a frame sent without `reqId` gets an error without one.

An envelope a phone sends has exactly the fields `wid`, `ke`, `kind`, `rev`,
`nonce`, `ct`; any other is `bad_request`. `wid` is 43 base64url characters,
`nonce` 16, and an envelope is at most 64 KiB.

Computer → relay frames (`widget.*`) also carry `reqId`, but a refusal comes
in the computer link's reply envelope, `{ok:false, reqId, error:{code,
message, details}}`, with `error.code` in capitals and its fields in
`details`: `QUOTA_FULL` (`details:{which}`), `ROTATING` (`details:{}`),
`STALE_KEY` (`details:{ke, notice}`, `notice` the account's current
`dataKeyNotice`), `KEYRING_EXISTS` (`details:{ke}`, see "Publishing from
a computer"), `BUSY` (`details:{}`, another computer holds the rotation;
see "Key rotation") and `LOCK_LOST` (`details:{}`, a rotation frame from a
computer that does not hold the lock). Writers with a write token get the same `error.code` and
`details`. The two forms differ:

- phone: `{type:"error", code:"stale_key", reqId, ke, dataKeyNotice}`
  (lower case, fields at the top level);
- computer and writer: `{ok:false, reqId, error:{code:"STALE_KEY", message,
  details:{ke, notice}}}` (capitals, fields in `details`).

#### The account's keys

Three keys, none of which ever leaves the user's devices unencrypted:

- `R`, the account root key (32 bytes), held only by the account's
  computers. A computer that joins the account gets it with the recovery
  code. It is replaced only when a computer that can no longer be trusted
  leaves (see "Key rotation").
- `K`, the widget content key, numbered by its epoch `ke` (1, 2, …). It is
  replaced whenever a device loses access (see "Key rotation"); computers
  and phones hold the current one only.
- the data key pair (X25519), replaced together with `K`.

From `R` every computer derives the account signing key, an Ed25519 key
pair with seed HKDF-SHA256(`R`, salt empty, info
`navide/widget-account-sign/v1`, 32 bytes); its public half is
`accountSignPub`. Phones never hold `R` or this key.

The relay only stores and hands out the blobs that hold them:

- `recovery`: `R` wrapped with the recovery code (Argon2id, then
  AES-256-GCM), `{salt, params, nonce, ct}`. Only a computer reads or
  replaces it.
- `keyring`: `{ke, nonce, ct}`, as AES-256-GCM under `R` (additional data
  `navide/widget-keyring/v1\n<ke>`), holding the current `K`, the
  computer list, the phone list and `removed` (below). Computers read `K`
  from it.
- `dataKey`: the data private key as AES-256-GCM under `K`, with the data
  public key in the clear, `{ke, pub, nonce, ct}` (additional data
  `navide/widget-datakey/v1\n<ke>\n<pub>`).
- `dataKeyNotice`: `{ke, pub, sig}`, `sig` the account signing key's
  signature over `navide/widget-datakey-notice/v1\n<ke>\n<pub>`.

The keyring's computer list has `{deviceId, signingKey}` for every computer
of the account (its pairing key); its phone list has
`{phoneId, signingKey, xpub}` for every phone that holds `K` (its pairing
key and its widget key-exchange key, below). A computer adds a phone when it
grants it `K` and drops it when the phone loses access. `removed` is
`[deviceId]`, the computers removed from the account (see "Computers on the
keyring"): a cumulative list of at most 64 entries, the oldest dropped
first when it would grow past that. The computer that commits a removal
rotation writes it; every keyring write keeps it unchanged otherwise. A
keyring with no `removed` reads as an empty list.

Every device keeps the highest `ke` it has accepted and never goes back:

- a computer refuses a keyring, `dataKey` or rotation grant whose `ke` is
  lower than that, or that disagrees with the `ke` of envelopes it has
  already opened;
- a phone refuses a key grant whose `ke` is not higher than the one it
  holds, and once it changes over it erases the old `K` and drops every
  envelope whose `ke` is not its current one;
- a writer is given `ke`, `pub` and `accountSignPub` when its write token
  is made, and later takes a new `pub` only from a `dataKeyNotice` that
  checks out against `accountSignPub` and whose `ke` is higher than the one
  it holds, so the relay can never hand it a key of its own or an old one.

A phone gets `K` from a computer it is paired with. It makes one X25519 key
pair for this, its widget key-exchange key, keeps it in the Keychain (Android
Keystore) and uses the same `xpub` every time, so that a rotation can seal
the new `K` to it ahead of time; a phone that pairs again with no pairing
left makes a new one. A phone uses this one exchange key for all its pairings, so its several
`phoneId`s share one `xpub`; the relay does not link them by it.
It asks:

`{type:"mobile.widgetKey.request", reqId, deviceId, xpub, sentAt, sig}`
(`deviceId` the computer asked, the one this connection's credential is
paired with), `sig` the phone's pairing-key signature over
`navide/mobile-widget-key/v1\n<reqId>\n<phoneId>\n<deviceId>\n<xpub>\n<sentAt>`,
where `phoneId` is the phone's id from pairing; the relay stamps it from the
authenticated connection, never from the frame. The relay forwards it to
that computer with that `phoneId` added (`desktop_offline` if it is not
connected). The computer answers only a phone it is paired with that is not
leaving (below), and adds it to the phone list. It answers the relay with
`{type:"mobile.widgetKey", phoneId, reqId, ke, epk, nonce, ct, sig, accountSignPub, removed, grantBy?}`;
the relay drops `phoneId`, adds the computer's `deviceId` and forwards it
to that phone:

`{type:"mobile.widgetKey", reqId, deviceId, ke, epk, nonce, ct, sig, accountSignPub, removed, grantBy?}`,
where `ct` is `K` under HKDF-SHA256(X25519(epk, xpub's private half), salt
empty, info `navide/widget-key/v1\n<phoneId>\n<reqId>\n<ke>`) with the same
text as additional data, and `sig` the granting computer's pairing-key
signature over
`navide/mobile-widget-key-grant/v2\n<deviceId>\n<phoneId>\n<reqId>\n<xpub>\n<epk>\n<ke>\n<sha256hex(nonce + ct)>\n<accountSignPub>\n<removed>`,
where `<removed>` is the grant's `removed` list sorted by the bytes of each
`deviceId` (ASCII order: `A`…`Z` before `a`…`z`) and joined with `,` (the
empty string when the list is empty). Each entry must be a wire `deviceId`
(`[A-Za-z0-9._:-]`, 8 to 128 characters), so none is empty or holds `,` or
a line break, and no entry may appear twice; otherwise the whole grant is
malformed (the phone drops it, the relay refuses it with `BAD_REQUEST`).
Without this `["A","B"]` and `["A,B"]` would sign the same text and a relay
could merge a removed computer into an entry that matches nothing. The relay
also refuses a grant whose `removed` holds a `deviceId` the account never
removed. `removed` is
required in every grant, `[]` when there is none: the granting computer
copies it from the keyring it holds (a rotation's grants from the keyring
it commits). A grant without `removed`, or signed over the `v1` text, is
refused like any malformed grant (dropped, no answer).
The phone checks `sig` with the key it pinned at pairing with `deviceId`
(or, for a grant made during a rotation by a computer it never paired with,
with the key `grantBy` certifies, below), opens `K`, and keeps `K`, `ke`
and `accountSignPub` in the Keychain (Android Keystore). It takes
`accountSignPub` only from a grant signed by a computer it pinned at
pairing; a grant whose `accountSignPub` differs from the one it holds is
refused. An account with no `K` yet answers
`{type:"error", code:"not_found", reqId}`: there are no widgets. A
request to a computer whose Navide Cloud account is not the one the phone is
signed in to gets the same `{type:"error", code:"not_found", reqId}`.

#### Key rotation

A device that loses access must not read what comes after, so `K` and the
data key pair are replaced every time a phone leaves: it is unpaired from a
computer (on the phone or on the computer, or the computer revokes it), it
signs out of Navide Cloud (by `mobile.account.logout` only, see "The
phone's account"), or its device token is revoked. A computer that
signs out or is removed triggers one too.

A computer that can no longer be trusted (lost, stolen) held `R`, the
account signing key and its pairing key, so a rotation that keeps `R` does
not lock it out. **To be designed** (its screens need a mockup first):
removing such a computer, which must be one operation that makes a new `R`
and recovery code, commits the rotation's keyring under the new `R`, gives
phones the new `accountSignPub` in a grant from a computer they pinned,
reissues every write token, and drops the computer from the computer list,
so phones drop its pinned key and refuse envelopes it signs. Until then a
rotation replaces only `K` and the data key pair. Designed in "Computers on
the keyring".

1. **Who leaves is decided on the devices.** A computer that performs or
   receives an unpair, or sees a phone's revocation, records that phone as
   leaving itself, starts a rotation and never takes the phone back from
   anything the relay says; a phone that pairs again comes back as a new
   entry with a new `phoneId` (and a new `xpub` when it held no other
   pairing). Leaving is per `phoneId`: unpairing or revoking
   one credential marks only that `phoneId` leaving, and its computer gets
   `widget.rotate.needed`. The phone's other `phoneId`s in the same account
   (which share its exchange key) are not leaving: after the rotation they
   get the new `K` as usual, by a `rotate:<ke>` grant or by sending
   `mobile.widgetKey.request`. A computer should expect this: after one
   `phoneId` leaves, the same phone's other `phoneId`s may still rightly
   receive `K` under the shared `xpub`, because that phone still pairs other
   computers. The relay also learns of every such event (the
   unpair frame, the sign-out, the revocation), stops serving widgets to that
   device at once, and records `rotation: {needed: true, since,
   leaving:[phoneId…]}` for the account. It sends
   `{type:"widget.rotate.needed", leaving:[phoneId…]}` to every computer of
   the account that is connected, and to each one that connects later until
   a rotation is committed: this is how an unpair made while every computer
   was off is caught up. Until then the relay keeps the old envelopes but
   serves them only to devices that still have access. A computer can ask:
   `{type:"widget.rotate.status", reqId}` → `{ke, needed, leaving:[phoneId…],
   lock}`, `lock` `null` or `{deviceId, ke, expiresAt}` (ms), listed only
   while it has not expired. The rotation frames are computer-side
   envelopes: `→ {…}` is the reply's payload, a refusal is in `error`.
2. **One computer takes it.** `{type:"widget.rotate.begin", reqId, ke}` with
   `ke` the next epoch → `{ke}`. The relay grants it to one computer at a
   time; while another computer holds the lock it answers
   `{ok:false, reqId, error:{code:"BUSY", message, details:{}}}`. The
   holder renews it (sent every 2 minutes) with
   `{type:"widget.rotate.renew", reqId}` (payload `{}`) → `{ke, expiresAt}`; it lapses 10
   minutes after the last renewal. A renew, stage or commit from a computer
   that does not hold the lock gets `LOCK_LOST`. While a rotation is
   under way, every write for the old epoch, phone removals included, is
   refused with `rotating` (a computer or writer gets `ROTATING`); the
   writer retries after the change-over. A
   rotation can also end without a commit (its lock lapses), so a phone
   does not wait for one: it sends a removal that came back `rotating`
   again after 60 seconds while connected, and on every reconnect, under the
   `K` it holds then. A removal a phone still holds unsent (or that came
   back `rotating` or `stale_key`) is sealed again after a change-over, under the new `K`
   and its new `wid`, before it is sent: the relay never has to work out a
   new `wid`. A removal the relay stored before `begin` is an envelope like
   any other: the rotating computer sees it as the widget's latest and
   leaves the widget out of the new epoch.
3. **It makes the new keys.** A random `K'` and data key pair, epoch `ke`.
   It fetches every envelope and value (`widget.sync` from cursor 0) and
   opens them with the old keys. It keeps an envelope only if its `sig`
   checks out against a key on the computer list (or, for a removal, on the
   phone list); the rest are dropped. If any widget it published itself is
   missing, or older than its own record, or its own removal is missing, the
   store has been tampered with: it aborts and does not commit. For each
   widget it re-seals the latest `def` and `data` under `K'`: new `wid` (from
   `K'`), `ke`, `rev` one more than the highest the widget had (or its own
   clock, whichever is higher), `by` the rotating computer, `agent` kept,
   signed with its pairing key. A widget whose latest envelope is a removal
   is left out. Every key-value value is opened with the old data private
   key and sealed again to the new data public key, with the same `rev`.
   The new keyring lists every computer and every phone except the leaving
   ones.
4. **It seals `K'` to every phone that stays**: each entry of the new phone
   list gets a `mobile.widgetKey` grant made ahead of time (`reqId`
   `rotate:<ke>`, `xpub` from the list, signed by the rotating computer).
   Each grant carries `grantBy: {deviceId, signingKey, xpub, sig}`
   (the rotating computer's `cert`, see "Computers on the keyring"), `sig`
   the account signing key's signature over
   `navide/widget-grant-by/v2\n<ke>\n<deviceId>\n<signingKey>\n<xpub>`,
   which certifies the rotating computer's pairing key and widget
   key-exchange key for epoch `ke`. `xpub` is required; a `grantBy` without
   it, or signed over the `v1` text, is refused like any malformed grant
   (dropped, no answer). Each grant also carries `removed`, signed as
   above. A phone
   takes an unsolicited grant only with `reqId` `rotate:<ke>` and a `ke`
   higher than its own; it checks `grantBy` against the `accountSignPub` it
   holds, then `sig` against the certified key. For epoch `ke` it accepts
   envelope signatures from the computers it pinned and from that certified
   key. The relay takes a grant only with `reqId` `rotate:<ke>`, `ke` the
   new epoch, `epk` 43 characters, `nonce` 16, `ct` at most 1024 and
   `accountSignPub` 43; it adds `deviceId`, the committing computer's. It
   delivers a grant to a phone only when both the account the phone is
   paired under and the one it is signed in to are this account.
5. **It stages, then commits all at once.** A whole store does not fit in
   one 1 MiB frame, so the new envelopes and values go first, in batches:
   `{type:"widget.rotate.stage", reqId, ke, envelopes?:[Envelope],
   values?:[Value]}` → `{envelopes, values}` (the counts staged so far),
   sent as many times as needed. It takes only envelopes of the new epoch
   with `kind` `def` or `data`. Stage and commit are capped: the staged
   bytes may not exceed the larger of the store's size at `begin` and the
   quota, plus 1 KiB per row for re-encryption, and the widget count the
   same way; a batch over either is not staged and gets `QUOTA_FULL`
   (`details:{which}`, `which` `storage` or `widgets`). Then
   `{type:"widget.rotate.commit", reqId, ke, keyring, dataKey,
   dataKeyNotice, grants:[{phoneId, grant}], tokens?:[{tokenId, kids}],
   counts:{envelopes, values}}` → `{ke, cursor}`, `counts` the totals it
   staged. The relay checks that `ke` is the next epoch, that the lock is
   this computer's and that `counts` matches what was staged (else
   `BAD_REQUEST`, `details:{staged:{envelopes, values}}`), and that no
   grant is for a phone on the leaving list, including one that started
   leaving after `begin` (else `BAD_REQUEST`, `details:{leaving:[phoneId…]}`;
   nothing is written), then in one step
   replaces every envelope and value of the account with the staged ones (old `wid`s and `kid`s are dropped), stores the
   blobs and grants, clears from the leaving list only the phones that
   were on it at `begin`, and moves the cursor on. It then sends
   `{type:"widget.rotated", ke, cursor}` (the new epoch and the cursor after
   the commit) to every connected computer of the account. A phone that
   started leaving during the rotation stays on the list: the relay sends
   `{type:"widget.rotate.needed", leaving}` again after the commit, and a
   computer rotates once more (from step 2). Within the caps above, the
   rewrite does not count against the account's quota. A commit that does not
   arrive leaves everything as it was; the next computer starts over. After
   the commit, an envelope, value or removal for an old `ke` is refused: a
   phone gets `{type:"error", code:"stale_key", reqId, ke, dataKeyNotice}`
   and fetches its grant (step 6) once the notice checks out; a computer
   gets `{ok:false, reqId, error:{code:"STALE_KEY", message,
   details:{ke, notice}}}`, reads the new keyring and publishes again.
6. **Phones change over.** Each remaining phone gets its grant as
   `mobile.widgetKey` with `reqId` `rotate:<ke>`: at once when it is
   connected (a widget push when it is not), and again once per
   `mobile.ready` (each time a connection comes online) until the phone sends
   `{type:"mobile.widgets.sync", reqId, cursor:0, reset:true}`; that reset
   sync is what stops the resending. The relay re-sends it only on a
   connection that signed in with an `accountToken` of the pairing's account
   and whose `phoneId` has a grant not yet synced. Relay → phone frames do not
   count toward the 120 frames per minute limit. A phone can
   also ask for it: `{type:"mobile.widgetKey.fetch", reqId, ke}` gets the
   grant the relay holds for this phone and epoch `ke` (its own `reqId` is
   still `rotate:<ke>`), or `not_found`, after which the phone asks a paired
   computer with `mobile.widgetKey.request` (a computer of another account
   answers `not_found` too, see "The account's keys"). It opens `K'`, erases the old
   `K`, then syncs from scratch:
   `{type:"mobile.widgets.sync", reqId, cursor:0, reset:true}`, which the
   relay answers with `reset:true` and everything.

   A phone learns that a newer epoch exists only from a `dataKeyNotice` whose
   signature checks out against the `accountSignPub` it holds and whose `ke`
   is higher than its own (in a `stale_key`, or in `mobile.widgets`, which
   carries the current `dataKeyNotice`); envelopes, values and data keys of
   another epoch are dropped and prove nothing, since the relay can write
   any `ke` on them. That signed notice is what it records, with the time
   it first saw it, and what makes it fetch its grant. Every successful
   change-over clears both. Its widgets keep
   showing their last content until then, but not for ever: a phone that
   has recorded a newer `ke` and still
   holds no grant for it 24 hours
   later shows a notice in place of each agent widget's content saying it
   needs to sync again (wording and look to be approved with a mockup
   first), and drops the notice as soon as it has changed over to the new
   `K` (before the catch-up arrives). A phone that is left out (it got
   no grant) gets `signed_out` or 4401 anyway: it already lost access.
7. **Writers change over.** A value sealed for an old epoch gets
   `STALE_KEY`; the writer checks `details.notice` (signature and a higher
   `ke`, above), seals the value again to the new `pub` and retries. Write tokens
   stay valid; the `kid`s they hold are recomputed by the computer that
   commits (their hashes change with `K'`) and the relay maps each token to
   its new `kid`s in the same commit.

Computers that did not rotate read the new `K` from the keyring with `R`
when they next see `ke` move on, and publish under it from then on. A
computer that finds a keyring with its own committed `ke` but a different
`K`, or one that disagrees with what it committed, starts another rotation
to the next epoch (a relay that granted the lock twice gains nothing but a
delay).

#### Computers on the keyring

**Agreed 2026-12-21** (decisions at the end of this section). It fills in
"To be designed" under "Key rotation". Removing a computer is implemented on
the relay; `widget.keyring.join` is agreed but not implemented there yet.
The phone side (below, "On the phone") is not implemented on Android or iOS
yet.

A computer entry on the keyring's list becomes
`{deviceId, signingKey, xpub, cert}`: `xpub` the computer's widget
key-exchange key (X25519, made like a phone's), `cert` the `grantBy` form
for the keyring's `ke`, `{deviceId, signingKey, xpub, sig}`, `sig` the
account signing key's signature over
`navide/widget-grant-by/v2\n<ke>\n<deviceId>\n<signingKey>\n<xpub>` (`xpub`
signed too, so a relay or phone can hand a key to a computer from its
cert in the clear). `xpub` is required and a `v1` cert is refused
everywhere. The relay
keeps the certs in the clear as `computers:[cert]`; `mobile.widgets` carries
the current ones. A phone checks each against the `accountSignPub` it holds
and, for its current `ke`, accepts envelope signatures from those keys as
it does from a `grantBy` key. A computer reads the list from the keyring
(opened with `R`) and checks the certs the same way. A relay can withhold a
cert (the phone then drops that computer's envelopes) but cannot make one.

**Joining.** A computer that read `R` from `recovery` with the recovery code
and opened the keyring adds itself; no other computer takes part. Holding
`R` it derives the account signing key, signs its own `cert`, and seals the
keyring again with its entry added, `ke` and `K` unchanged:

`{type:"widget.keyring.join", reqId, ke, base, keyring, cert}`, `base` the
`nonce` of the keyring it opened →
`{type:"widget.keyring.join.result", reqId, ke}`.

A computer that joins takes its own `deviceId` out of the keyring's
`removed` (a computer that was removed and is signed in again by the user
joins this way).

No rotation: a holder of `R` can already open the keyring and read `K`, so
joining grants it nothing it lacked. A rotation re-signs every entry's
`cert` for the new `ke`: `widget.rotate.commit` gains `computers:[cert]`.

Relay checks, each refusal in the computer error format:

- the sender is a computer of the account, else `REVOKED` (`details:{}`);
- no rotation is under way, else `ROTATING`;
- `ke` and `keyring.ke` equal the stored keyring's `ke`, else `STALE_KEY`;
- `base` equals the `nonce` of the keyring the relay holds, else
  `KEYRING_CHANGED` (`details:{ke}`): another keyring write got there
  first; it reads the keyring with `widget.keys.get` and joins again. The
  relay compares only `ke` and `nonce` and interprets nothing else in the
  keyring; every keyring write is sealed with a new `nonce`, so every write
  changes it;
- `cert.deviceId` is the sender's `deviceId` (stamped from the connection),
  else `BAD_REQUEST`.

**Removing.** A computer is removed when the user removes it on another
computer of the account, or when its device is revoked. It held `R`, so every
removal is a rotation that also replaces `R`. A computer that signs itself
out is not a removal: it erases `R` itself and the account keeps `R` (no new
recovery code); `K` and the data key pair rotate as for any device that
leaves. It signs out with `auth.logout {leaveKeyring:true}`: the relay
drops only that computer's cert from `computers` (`R` and `recovery` are
unchanged) and sends every other connected computer of the account
`{type:"widget.computer.left", deviceId, reason:"signed-out"}`. Phones get
no new frame: on `mobile.widgets.changed` they sync again.

Only a computer removes a computer. `auth.token.revoke` always takes the
account password; `devices.remove` takes it on an account that holds agent
widget keys (see below).
Removing a computer also revokes its device tokens, so it cannot connect
again under a new `deviceId`: the removing computer finds the computer's
`tokenId` with `auth.tokens.list`, then calls
`auth.token.revoke {tokenId, password}` (or `devices.remove {deviceId,
password}`), which removes another computer of the same account (a computer
signs itself out with `auth.logout`). `devices.remove` asks for the password
only on an account that holds agent widget keys; on other accounts it is
unchanged. Refusals, in the computer error format:

- `password` missing or wrong: `AUTH_REJECTED` (counted like a password
  change; too many: `RATE_LIMITED`);
- the caller is signed in with a phone's token: `FORBIDDEN`. A phone
  connection's own frames have no removal; a frame that is not a phone's
  gets `{type:"error", code:"unsupported"}`;
- `tokenId` is the caller's own token, or another token of the caller's
  `deviceId`: `BAD_REQUEST` (use `auth.logout`);
- `tokenId` is not a live token of this account: `NOT_FOUND`.

`auth.token.revoke` answers `{tokenId, revoked:true, removedDeviceId}`. Both
calls remove the computer from the account the same way: every token it holds
or connected with, and every phone credential it approved (those phones get
`mobile.revoked` / 4401, condition 2 below). "Itself" is the device the
caller's token is bound to, not the `deviceId` it claimed at hello. A phone's
token is still revoked without the password: that is not a removal.

The removed computer is told, and stops retrying:

- each of its connections gets `{type:"auth.revoked", payload:{deviceId,
  reason:"device-removed"}}` and is signed out (the socket stays open, as
  for every `auth.revoked`; close code 4401 is the phone's, not the
  computer's);
- an `auth.hello` with any of its tokens gets `AUTH_REJECTED` with
  `details:{reason:"computer_removed"}`. The app shows that this computer was
  removed from the account and does not retry with that token; signing in
  again with the password works, and the computer then joins with the new
  recovery code. A token that is unknown or revoked for another reason gets
  `AUTH_REJECTED` without `details.reason`, as before.

The relay refuses the removed computer's widget frames with `REVOKED`
(`details:{}`) until the commit below (also when it signs in again with the
password), and sends `{type:"widget.rotate.needed", leaving,
leavingComputers:[deviceId…]}` as for a phone, to every connected computer
and to each that connects later until the commit; `widget.rotate.status`
also answers `leavingComputers`. A remaining computer takes the rotation
(`widget.rotate.begin` as usual) and does, in its one commit:

1. a new `R'` and recovery code, shown to the user on that computer;
   `accountSignPub'` from `R'`;
2. the keyring for `ke` under `R'`, without the leaving computers, every
   remaining entry with a `cert` signed by the new account signing key, and
   the leaving computers added to its `removed` (at most 64, the oldest
   dropped first);
3. for each remaining computer, `R'` sealed to its `xpub`;
4. phone grants as in step 4 of "Key rotation", carrying `accountSignPub'`;
   `grantBy` is signed with the new account signing key.

`{type:"widget.rotate.commit", reqId, ke, keyring, dataKey, dataKeyNotice,
grants, tokens?, counts, computers:[cert], root:{recovery, recoveryBase,
removed:[deviceId], rootGrants:[{deviceId, epk, nonce, ct, sig}]}}`, after
the `widget.rotate.stage` batches. A rotation that replaces `R` writes the
new keyring and the new `recovery` (`R'` wrapped with the new recovery
code) in this one commit, never one without the other: a keyring under `R'`
with the old `recovery` would leave the account unrecoverable.
`recoveryBase` is required: the `nonce` of the `recovery` it replaces
(`null` when the account has none). `removed` lists `deviceId`s, those of `leavingComputers`. Each
`ct` is `R'` under HKDF-SHA256(X25519(epk, xpub's private half), salt
empty, info `navide/widget-root/v1\n<deviceId>\n<ke>`), the same text as
additional data; `sig` the committing computer's pairing-key signature over
`navide/widget-root-grant/v1\n<deviceId>\n<ke>\n<epk>\n<sha256hex(nonce + ct)>\n<accountSignPub'>`.

Beyond a plain commit the relay checks, else `BAD_REQUEST` with
`details:{leavingComputers}`:

- while `leavingComputers` is not empty, `root` is present, `removed` is
  exactly the account's `leavingComputers`, and it holds not the sender;
- `root` comes with `computers`, and neither `computers` nor `rootGrants`
  names a computer in `removed`; one `rootGrant` per `deviceId`;
- `root.recoveryBase` is present.

`root.recoveryBase` that is not the `nonce` of the stored `recovery` is
`KEYRING_CHANGED` with `details:{ke, keyringNonce, recoveryNonce}` (the
stored keyring's `ke` and `nonce` and the stored recovery's `nonce`); a
commit whose blobs are exactly the stored ones (a retry of a commit that
went through) is answered as a success and changes nothing.

A commit that removes a computer while another one is being removed fails
this check; the committing computer reads `leavingComputers` from the
details (or from `widget.rotate.needed`), adds it, and commits again under
the same lock.

Then, in one step with the rest of the commit (all of it or none of it), the
relay replaces `recovery`, stores each `rootGrant` for its computer
(replacing every earlier one), drops the certs of the computers in
`removed` from `computers`, revokes every write token, and clears
`leavingComputers`. Computers hear `{type:"widget.rotated", ke, cursor,
rootChanged:true}`; a commit without `root` leaves `rootChanged` out.

`widget.keys.get` gains `rootGrant` for the asking computer:
`{deviceId, by, ke, epk, nonce, ct, sig}`, `by` the committing computer's
`deviceId`, `ke` the epoch of that commit. It is served whatever the current
`ke` is, until the next commit with `root` replaces it.

A remaining computer that sees `ke` move on (`widget.rotated`, or on
reconnecting, the `ke` from `widget.keys.get` or `STALE_KEY`) and cannot open
the keyring with `R` reads its `rootGrant` with `widget.keys.get`, checks
`sig` against the `signingKey` of `by` on the list it already holds, opens
`R'`, and erases `R`. A computer that was offline does the same when it
connects again: the relay keeps its `rootGrant`. If `by` is not on the list
it holds (it was offline through more than one removal), or it has no
`rootGrant`, it cannot open the keyring and asks the user for the new
recovery code, as a computer that joins.

**On the phone.** A phone takes a grant whose `accountSignPub` differs from
the one it holds (`accountSignPub'`) only when all of these hold:

- `sig` verifies under the signing key it pinned at pairing for the
  frame's `deviceId` (the pinned `deviceId` equals the grant's; a key
  `grantBy` certifies does not count), and that computer is in neither the
  grant's `removed` nor the phone's own;
- the pairing it pinned that key under is the credential the grant
  came on (the same `phoneId`), or one whose last `sameAccount` is `true`;
- `ke` is higher than the one it holds, and at most 64 higher. A grant whose
  `ke` is more than 64 above the held one is ignored (whatever its
  `accountSignPub`), and the phone sends `mobile.widgetKey.request` to its
  pinned computers instead. The cap does not apply to the answer to the
  phone's own request: a grant whose `reqId` is one the phone sent and still
  waits on, signed by the pinned computer it sent that request to, is taken
  whatever its `ke` (so a phone that fell far behind is not stuck asking).
  A `reqId` is good for one grant: once the phone takes a grant for it, that
  `reqId` is spent and any later grant carrying it is ignored. With several
  requests outstanding, each `reqId` is matched only to the computer that
  request was sent to.

Only a grant taken this way, one that replaces `accountSignPub` (a removal
rotation's), applies its `removed`; a grant under the `accountSignPub` the
phone already holds carries `removed` in its signed text but does not apply
it. Applying it, the phone adds each listed `deviceId` to its own `removed`
(a set: an id already in it stays where it is and takes no second entry),
drops it from its pinned keys and from the computers it accepts envelope
signatures from, and from then on refuses grants and envelopes signed by it.
A `removed` that names the grant's own `deviceId` makes the grant malformed
(dropped). An id the phone does not know is added all the same. The phone's
`removed` holds at most 64 entries (the oldest dropped first) and lives with
its pairings: an app that is reinstalled keeps none of it, as it keeps no
pairing. An id leaves it in two ways only:

- pairing again with that computer (the user is there to scan);
- a cert naming that `deviceId` that is `v2`, has the phone's current `ke`
  and verifies under the `accountSignPub` the phone holds, whether it comes
  in `computers:[cert]` or as the `grantBy` of a grant. This is how a
  computer that was removed and joined again (with the new recovery code)
  is accepted again. It is safe because a removal rotation always replaces
  `accountSignPub`: the removed computer never gets the new `R'`, so it
  cannot sign a cert under the key the phone holds once it has taken that
  rotation's grant; only a computer holding the current `R` can, which is
  one the user let join.

A grant with a new `accountSignPub` that the phone does not take because
`sig` verifies only under a key `grantBy` certifies (the rotation was
committed by a computer it never paired with) is not yet a reason to give
up: the phone first sends `mobile.widgetKey.request` to each pinned computer
not in its `removed` and decides on their answers (v2 grants, taken by the
rules above). Only when none of them gives it a grant it can take does it
enter the state below. The wait is 60 seconds of time connected, added up
across connections. It starts at the first such grant (one that verifies
only under a key `grantBy` certifies) after the phone last changed over to
a new `K`, and nothing restarts it until the next change-over: not the same
grant again, and not a grant for another `ke`, so a relay cannot stretch the
wait by sending ever new `ke`s. Such a grant also counts as
having seen a newer `ke` (its `ke` is higher than the phone's), recorded
with the time first seen, so the 24-hour notice of "Key rotation" step 6
applies to it as well. While it waits the phone keeps its `K` and goes on
opening envelopes of its current `ke` as before; it clears nothing on screen.

The phone's accepted computers for its current `ke` are its pinned keys,
the `grantBy` key of the grant it holds, and the `computers:[cert]` of
`mobile.widgets`, each less any `deviceId` in its `removed`. Each cert must
be `v2`, have the phone's `ke`, and verify under the `accountSignPub` it
holds; any other cert is skipped. Each list it receives replaces the
previous one as a whole; a first page of `mobile.widgets.sync` without
`computers` counts as an empty list. When the phone changes over to a new
`ke` it clears the list until the next one arrives.

Residual risk, accepted: a computer that is later removed, working with
the relay, can lock a phone out of the remaining computers as long as the
phone has not yet taken the real removal rotation's grant. It held the
account signing key and its own pinned pairing key while it was trusted, so
it can sign a grant with a new `accountSignPub` and a `removed` of its
choosing, either made ahead of time or signed live after the removal; the
relay withholds the real grant and delivers this one. The 64 cap limits
only grants made ahead of time (they must guess a `ke` within 64 of the
phone's when delivered); a grant signed live can use the right `ke` and is
not stopped by it. Once the phone has taken the real removal grant, the
removed computer is in its `removed` and everything it signs is refused.

Test cases (besides the vectors below), for phones:

- a computer removed and then joined again: once a `computers:[cert]` (or a
  `grantBy`) naming it, `v2`, for the phone's `ke` and verifying under the
  held `accountSignPub` arrives, it leaves `removed` and its envelopes are
  accepted again;
- the answer to the phone's own `mobile.widgetKey.request` with a `ke` more
  than 64 above the held one is taken; the same grant unsolicited (`reqId`
  `rotate:<ke>`) is ignored;
- the 60-second wait: a second grant, for the same `ke` or a different one,
  does not restart it; time spent disconnected does not count; it starts
  again only after a change-over;
- a `reqId` is spent once a grant for it is taken: a second grant with the
  same `reqId` is ignored, and with two requests outstanding a grant signed
  by the computer of the other request is not taken for this one;
- `removed` is a set: a grant listing an id already in it leaves the list
  unchanged in content and order, and the 64 limit counts distinct ids.

Test vectors (the keys of the widget vectors: pairing Ed25519 seed bytes
32..63, `signingKey` `Kay64UG8yvCyLhqU000LxzYeUm0L_hLIl5S8kyKWbdc`):
`deviceId` `3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35`, `phoneId`
`9b1d2c3e-4f5a-4b6c-8d7e-1f2a3b4c5d6e`, `reqId` `rotate:2`, `xpub`
`eaYx7t4b-cmPEgMs3q3Q56B5OY_HhriMyEbsia-FpRo`, `epk`
`YGFiY2RlZmdoaWprbG1ub3BxcnN0dXZ3eHl6e3x9fn8` (bytes 96..127), `nonce`
`AAECAwQFBgcICQoL` (bytes 0..11), `ct`
`gIGCg4SFhoeIiYqLjI2Oj5CRkpOUlZaXmJmam5ydnp-goaKjpKWmp6ipqqusra6v`
(bytes 128..175), so `sha256hex(nonce + ct)`
`a27bf81813ff062b039a15e0cfafe5233914b1a3964c32b73382a8905001a7b5`,
`ke` 2, `accountSignPub` `Pg14omFfwrzic21j3bsZ9sgzSEf8epu3kGk03PhRn9k`.

- `removed` `[]` (text ends in `\n` and the empty string):
  `sig` `u6MWl0OU4I9AlEZd5-9hxlrkScrT0tTJ2erVgEIv1IXkt4osd22FYGkWlqoqUGKQOcl-ihueMs5Z7hN-in5YCg`
- `removed` `["a1b2c3d4-0000-4000-8000-000000000002",
  "a1b2c3d4-0000-4000-8000-000000000001"]` (signed sorted:
  `a1b2c3d4-0000-4000-8000-000000000001,a1b2c3d4-0000-4000-8000-000000000002`):
  `sig` `e1gQI3AEYl-dCVqvg12ptV5RH38KqhgLEPKYG1Ht43NgO5SswK5q-tSy0z4BG7O7zo1no_xDcTgm9bT6YPO3DA`
- `removed` `["a1b2c3d4-lower-0001", "Z9-desk.mini:01",
  "A1B2C3D4-UPPER-0001"]` (byte order:
  `A1B2C3D4-UPPER-0001,Z9-desk.mini:01,a1b2c3d4-lower-0001`):
  `sig` `oLu-XZhBBnaA97mws6pH72EeX4Jd2AWXZtGpiwcZaDtZz9Z0BHr7PRIGGZPADd9WE8uLzrppx0hUqY_s4_XaDg`

A phone whose pinned computers are all in `removed` cannot take
`accountSignPub'` (accepted). It enters a "needs to pair another computer"
state as soon as one of these holds:

1. it gets a grant whose `ke` is higher than the one it holds, whose
   `accountSignPub` differs from the one it holds, and whose `sig`
   verifies under none of the signing keys it pinned (`grantBy.sig` is
   signed by the account signing key, so it says nothing about who sent the
   grant), and the `mobile.widgetKey.request` it then sends to each pinned
   computer not in its `removed` brings no grant it can take (no such
   computer, each answers `not_found` or a refusal, or none is reachable
   within 60 seconds of being connected); the frame's `deviceId` and `grantBy.deviceId` are filled in or
   passed on by the relay and prove nothing alone (this is how the phone
   tells it was left out of a removal rotation: the computers it pinned
   are in a `removed` it cannot verify). A relay can
   forge such a grant and make the phone drop `K` and enter this state;
   that is accepted: it costs availability only, which a relay can take by
   closing the connection anyway, and neither `K` nor any content leaks;
2. the relay ended its last credential with `mobile.revoked` or 4401 (the
   relay revokes every credential a computer approved when that computer is
   removed from the account, and every credential of the account when its
   password is changed or reset, and tells an online connection at once with
   `mobile.revoked`, then 4401). The app returns to the pairing screen as for
   any 4401; agent widgets already placed show the notice below, not empty;
3. it is signed in, holds at least one credential, and every credential's
   last `sameAccount` is `false` (each tried as above): no computer it paired
   with is on the signed-in account.

A computer that only signs itself out (`auth.logout`) or signs in to
another account is none of these: its phone credentials stay valid, the
relay pushes `mobile.roster` with its panes `disconnected`, clears its open
prompts with `mobile.prompt.cleared`, and frames for it (dispatch, prompt
answers, settings) get `desktop_offline` until it returns or is removed. No
new frame is needed on the phone (`widget.computer.left` goes to computers
only, see "Removing").

In that state the phone erases `K`, drops every envelope
and value (widgets, their data and its sync cursor included), keeping only
the highest `rev` it recorded per widget (so an older envelope is still
ignored after it pairs again) and which home-screen widget shows which
widget (so placed widgets come back in place), and shows a notice in place of each agent widget's content
saying it needs to pair another computer (wording and look to be approved
with a mockup first). Its widgets never sit empty without that notice. The
state ends when it pairs with a remaining computer and takes its grant, then
syncs with `reset:true`.

Write tokens after `R` changes: reissue is specified in the server's own
documentation (owned by the relay team).

**Threat model.** A removed computer holds the old account signing key and its
pairing key until the commit. Three measures together stop it from acting
first (rotating, removing the others):

- the relay answers its widget frames `REVOKED`;
- at commit the relay checks that `removed` does not hold the sender;
- a phone takes `accountSignPub'` only from a computer it pinned that is
  not in `removed`.

The first two rely on trusting the relay to enforce its rules; they are not
cryptographic guarantees. The third is checked on the phone.

Decisions (2026-12-21):

- A computer that signs out on its own keeps `R`: it erased `R` itself, so
  no new recovery code. Removal from another computer, or a revoked device,
  always replaces `R`.
- Only a computer starts a computer's removal (a phone holds no `R` and
  cannot commit): the relay refuses it from a phone's token with
  `FORBIDDEN`.
- Removing a computer takes the account password: always by
  `auth.token.revoke`, and by `devices.remove` on an account that holds
  agent widget keys.
- Screens: the new recovery code is shown on the account's recovery-code
  card; the removal is a confirmation followed by three steps (sign that
  computer out, update the other computers and phones, make the new
  recovery code). Look and wording are approved with a mockup first.
- A computer's `cert` and every `grantBy` sign the computer's `xpub` too
  (`navide/widget-grant-by/v2`); `xpub` is required and `v1` is refused.
- A rotation that replaces `R` writes the new keyring and the new
  `recovery` in one commit, with `recoveryBase` required; a mismatch is
  `KEYRING_CHANGED` (`details:{ke, keyringNonce, recoveryNonce}`), and a
  write identical to the stored one is answered as a success.
- A `recovery` put is signed, required, by a computer holding a cert
  (`navide/widget-recovery-put/v1`); removing a computer drops its cert.
- A computer that signs itself out (`auth.logout {leaveKeyring:true}`)
  drops only its own cert, `R` unchanged; the relay tells the other
  computers with `widget.computer.left {deviceId, reason:"signed-out"}`,
  and phones sync again on `mobile.widgets.changed`.

#### Reading

After `mobile.ready` the phone catches up:

`{type:"mobile.widgets.sync", reqId, cursor}` (`cursor` 0 the first time) →
`{type:"mobile.widgets", reqId, cursor, envelopes:[Envelope], values:[Value], reset?, more?, dataKey?, dataKeyNotice?}`
with every envelope and value changed after `cursor` (all of them for 0) and
the new `cursor` to keep. The answer comes in pages: with `more:true` the
phone asks for the next page with the `cursor` it got. A `cursor` too old
(below), a `cursor` ahead of the relay, or `reset:true` all start again from
0, marked `reset:true`. The phone applies a reset's deletions and saves the
`cursor` only after the last page (no `more`). `Envelope` is `{wid, ke, kind, rev, nonce, ct}` and
`Value` is `{kid, ke, rev, epk, nonce, ct}` exactly as published (one
without `ke` is dropped); `dataKey` is present when it changed, and
`dataKeyNotice` is the account's current one. A phone whose `cursor` is older
than the relay keeps `removed` envelopes for gets `{…, reset:true}` and
everything, and drops what it holds that is not in it; a phone asks for the
same with `reset:true` in its `mobile.widgets.sync` (after a change-over).

Later changes arrive as they happen:
`{type:"mobile.widgets.changed", cursor, envelopes, values}`. A phone that
sees a `cursor` more than one past its own syncs instead of applying it.
Nothing needs an ack: the cursor is the receipt.

#### Removing from the phone

`{type:"mobile.widget.remove", reqId, envelope}`: a `removed` envelope the
phone made itself, sealed under `K` like any other, with `by`
`phone:<phoneId>`, `agent` `""`, `sig` the phone's pairing-key signature, and
`rev` above every `rev` it holds for that widget (its own clock, or one more
than the highest). The relay stores it as that `wid`'s latest envelope (it
always goes through, quota or not), answers
`{type:"mobile.widget.remove.accepted", reqId, wid}` once it is stored,
forwards it to the account's other phones, and sends it, stamped with
`phoneId`, to every computer of the account, again on each reconnect until
the computer answers `widget.removed.ack {reqId}` (kept 30 days). A computer
that pairs with that phone checks `sig` and then tells the agent the widget
was removed; it ignores the envelope otherwise. As for unpairing, only
`accepted` proves the removal arrived; the phone keeps the frame and sends it
again otherwise, with the same `reqId`: a removal the relay could not store
is answered `unavailable`, and a resend of one already stored is answered
`accepted` again. The relay never makes a removal of its own. The envelope's
`ct` is at most 4 KiB, else `{type:"error", code:"bad_request", reqId}`. A removal for a `wid` no longer
in the store is still answered `accepted`, but the relay neither stores it
nor sends it to computers.

#### Publishing from a computer

`{type:"widget.put", reqId, envelope}` → `{type:"widget.put.result", reqId, cursor}`
or `{ok:false, reqId, error:{code:"QUOTA_FULL", message, details:{which}}}`.
A `rev` not higher than
the stored one for that `wid` and `kind` is answered with the stored
`cursor` and changes nothing.
`{type:"widget.kv.put", reqId, value}` works the same way.

`widget.keys.put` creates the account's keys once, at epoch 1, and later
replaces the current epoch's `keyring` or `recovery`:

- create: `{type:"widget.keys.put", reqId, ke:1, keyring, dataKey,
  dataKeyNotice, recovery?}`. `keyring`, `dataKey` and `dataKeyNotice` are
  the blobs of "The account's keys", the same as in `widget.rotate.commit`,
  all for epoch 1 (each blob's `ke` is 1). `ke` is the epoch the computer
  expects to create, and the frame is a compare-and-set on it: the relay
  stores the blobs only if the account has no keyring yet, and answers
  `{type:"widget.keys.put.result", reqId, ke:1}`. If the account has a
  keyring it stores nothing and answers
  `{ok:false, reqId, error:{code:"KEYRING_EXISTS", message, details:{ke}}}`,
  `ke` the stored keyring's epoch. `recovery` is sent only by a computer
  that made `R` for this create; it is stored with the rest or not at all.
  With no keyring stored, a `ke` other than 1, or a blob whose `ke`
  differs, is `BAD_REQUEST`. Any put that carries `dataKey` or
  `dataKeyNotice` while the account has a keyring is `KEYRING_EXISTS`.
  Later epochs come only from `widget.rotate.commit`.
- update: `{type:"widget.keys.put", reqId, ke, keyring, base}` (no
  `dataKey`, no `dataKeyNotice`), `ke` the current epoch and `base` the
  `nonce` of the keyring the computer read, replaces the keyring of the
  current epoch, as when a computer adds a phone to the phone list on
  granting it `K`; answered `{type:"widget.keys.put.result", reqId, ke}`.
  The relay checks, in this order, and a refusal stores nothing:
  1. the account has a keyring and the frame carries `dataKey` or
     `dataKeyNotice`: `KEYRING_EXISTS` (`details:{ke}`);
  2. a rotation is under way: `ROTATING`;
  3. `ke` (or `keyring.ke`) is not the current epoch: `BAD_REQUEST`;
  4. `base` is missing or is not the `nonce` of the keyring the relay holds
     (another computer wrote first): `KEYRING_CHANGED` (`details:{ke}`).

  On `KEYRING_CHANGED` the computer reads the keyring with
  `widget.keys.get`, makes its change again on it and retries. Every
  keyring write has a new `nonce` (as for `widget.keyring.join`, see
  "Computers on the keyring").
- recovery: `{type:"widget.keys.put", reqId, recovery, ke, base,
  recoveryBase, sig}` replaces `recovery` and nothing else; `recovery` and
  `keyring` never travel in one frame. `ke` is the current epoch, `base`
  the `nonce` of the keyring the computer read, and `recoveryBase` the
  `nonce` of the `recovery` it replaces, always sent (`null` when the
  account has none). `sig` is the sending computer's pairing-key (Ed25519)
  signature, by the `signingKey` of its cert, 86 characters of base64url
  without padding, over the UTF-8 text (no trailing `\n`)
  `navide/widget-recovery-put/v1\n<deviceId>\n<ke>\n<base>\n<recoveryBase>\n<digest>`:
  `deviceId` the sender's, `ke` in decimal, `recoveryBase` the empty
  string when `null`, and `digest` the lowercase hex SHA-256 of the UTF-8
  of `salt`, `nonce`, `ct`, `params.alg`, `params.v`, `params.m`,
  `params.t` and `params.p` joined by `\n` (numbers in decimal, no
  fraction). The relay checks in this order, each check only once the
  ones before it passed, and a refusal stores nothing:
  1. the token is revoked, not bound to the sending device, or a legacy
     token: `REVOKED`;
  2. a malformed field (the shape of `recovery`, Argon2 parameters above
     their limits, `ke` not a positive integer, `base` not strict
     base64url, `recoveryBase` neither `null` nor base64url):
     `BAD_REQUEST` (no `reason`);
  3. the account has no keyring: `NOT_FOUND`;
  4. no `sig`: `BAD_REQUEST` (`details:{reason:"unsigned"}`);
  5. a `sig` that is not 86 characters of base64url: `BAD_REQUEST` (no
     `reason`);
  6. the sender has no cert in `computers`: `BAD_REQUEST`
     (`details:{reason:"no_cert"}`); a computer whose cert was dropped
     (removed or signed out) cannot replace `recovery`;
  7. `sig` does not verify under the cert's `signingKey`: `BAD_REQUEST`
     (`details:{reason:"bad_signature"}`);
  8. a rotation is under way: `ROTATING`;
  9. `recovery` is exactly the stored one (a retry of a put that went
     through): answered `{type:"widget.keys.put.result", reqId, ke,
     recoveryNonce}`, changing nothing;
  10. its `nonce` belongs to a `recovery` that was replaced earlier, or
      equals the stored one with other content: `BAD_REQUEST`
      (`details:{reason:"recovery_replayed"}`);
  11. `ke` is not the current epoch: `STALE_KEY` (`details:{ke,
      dataKeyNotice}`);
  12. `base` is not the `nonce` of the stored keyring, or 13.
      `recoveryBase` is not the `nonce` of the stored `recovery`:
      `KEYRING_CHANGED` with `details:{ke, keyringNonce, recoveryNonce}`;
  14. the stored blobs changed between these checks and the write:
      `KEYRING_CHANGED`.

  On `STALE_KEY` or `KEYRING_CHANGED` the computer reads the blobs with
  `widget.keys.get` and decides again.

`{type:"widget.keys.get", reqId}` →
`{type:"widget.keys", reqId, keyring, dataKey, dataKeyNotice, recovery}`
with the stored blobs (each absent when none is stored).

A computer that gets `KEYRING_EXISTS` lost the race to create epoch 1:

1. It keeps nothing it made for the create: its `K`, data key pair and,
   if it made them, its `R` and `recovery` are erased and never sent again.
   It does not retry the create.
2. It reads the stored blobs with `widget.keys.get`.
3. If it holds `R` from before the create, it opens the stored `keyring`
   with it (the rules of "The account's keys" on `ke` apply), takes `K`,
   `ke` and the data key pair from it and `dataKey`, and checks
   `dataKeyNotice` against the `accountSignPub` it derives from `R`.
4. If it made `R` for the create, it has no `R` of the account: it joins
   like any other computer, reading `R` from the stored `recovery` with the
   recovery code the user enters, then does step 3.
5. Until it holds the stored `K` it publishes nothing; a write it was asked
   for waits and is sealed under that `K`.

Writers other than the user's devices write `Value`s over HTTPS with a write
token (see the server's own documentation); the relay forwards them like any
other change.

#### Quota and push

`{type:"mobile.widgets.quota", limits:{storageBytes, widgets, writesPerMinute}, used:{storageBytes, widgets}}`
arrives after `mobile.ready` and on change, on the phone and the computer
(`widget.quota`), so neither builds the numbers in. When a write is refused
for the quota the relay also sends `{type:"mobile.widgets.quotaFull", which}`
to the account's phones (pushed when offline, at most once a day per `which`).

A phone registers its WidgetKit push token beside its notification token:
`mobile.push.register` may carry `widgetPushToken` (iOS 26 and later). When a
change arrives for a phone that is not connected, the relay sends a widget
push (iOS: `apns-push-type: widgets`, `{"aps":{"content-changed":true}}`;
Android: an FCM data message `{kind:"widgets"}`), at most one per phone per
minute; the phone wakes, syncs and reloads its widgets. Push carries nothing
else.

## Not in v1

Push notifications, dispatching work, answering prompts, and pane output.
