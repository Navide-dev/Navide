# Mobile client protocol (v1)

What the phone sends and expects. JSON text frames over one WebSocket.

## Pairing

1. The desktop shows a QR code:
   `navide://pair?v=1&d=<desktopId>&k=<desktopKey>&n=<desktopNonce>&c=<code>`
   `desktopKey` is the desktop's Ed25519 public key (base64url). The code is
   single use and expires within minutes. The QR carries no credential.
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
   attempts), `invalid_code`, `expired` (the code is stale) or
   `desktop_offline` (the computer is not online; shown as such, not as a
   network error).
3. Both screens show six digits:
   `sha256("navide/mobile-pair/v1" ‖ desktopKey ‖ phoneKey ‖ desktopNonce ‖ phoneNonce)`,
   first four bytes as a big-endian integer, mod 1,000,000. The desktop key
   comes from the camera, so a relay that substitutes the phone key makes the
   digits differ.
4. The user presses Trust on the desktop. The phone receives
   `{type:"mobile.pair.approved", phoneId, token, deviceName, signature}`, where
   `signature` is the desktop's Ed25519 signature over
   `"navide/mobile-approval/v1\n<desktopId>\n<phoneKey>\n<phoneNonce>"`.
   The phone verifies it with the key from the QR before storing anything.
   A declined request arrives as `{type:"mobile.pair.rejected"}`. A request
   nobody answers within five minutes ends with `{type:"error", code:"expired"}`
   after `pending`, which the app shows as a timeout ("scan the code again").

## Session

- `{type:"mobile.hello", phoneId, token}` → `{type:"mobile.ready"}`
- `{type:"mobile.roster", desktops:[{deviceId, deviceName, panes:[PaneSummary]}]}`
  — a full snapshot on every change. `PaneSummary` is exactly
  `{name, agentKey, status, awaitingKind, workspace}`; the app ignores any
  other field. While a computer is offline its panes arrive with status
  `disconnected`, shown as Offline.
- `{type:"ping"}` every 20 s, answered with `{type:"pong"}`. A connection with no frame for 50 s is treated
  as dead. Reconnects back off from 1 s to 30 s with jitter, and reconnect
  immediately when the app returns to the foreground.
- Removal on the desktop: `{type:"mobile.revoked"}` or close code 4401. The
  app deletes its stored credential and returns to the pairing screen.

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

### Prompts and approvals (A5)

`{type:"mobile.prompt", deviceId, workspace, paneName, promptId, kind, title, body, options:[{id,label}], allowText, multiSelect, allowKeys}`
— `kind` `"permission"` or `"question"`; text has secrets masked; a missing
flag means false. `multiSelect`: the options are checkboxes (pick one or more,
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

Reply: `{type:"mobile.prompt.answer.result", promptId, state, reason?}` with
`state` `delivered`, `gone`, `rejected` (reasons include `stale`, `replay`,
`changed`, `bad_signature`) or `desktop_offline`. A malformed answer gets
`{type:"error", code:"bad_request", promptId}`.

### Replies from a pane

When a pane answers something this phone sent it:
`{type:"mobile.reply", deviceId, workspace, paneName, replyId, inReplyTo, text, at}`
(`inReplyTo` is the dispatch `msgKey`, or empty). Replies that arrive while the
phone is offline are pushed and sent after the next `mobile.ready`; each
`replyId` arrives once.

### Quota and recent work

`{type:"mobile.quota", deviceId, items:[{agentKey, label, percent, resetsAt}]}`
(`percent` 0–100 used, `resetsAt` ms or null), after `mobile.ready` and on change.

`{type:"mobile.event", event}` and `{type:"mobile.events.list"}` →
`{type:"mobile.events", events:[…]}`, each event
`{id, deviceId, workspace, paneName, kind:"completed"|"failed", at, title}`.

### Push

`{type:"mobile.push.register", pushToken, platform:"ios"|"android"}` →
`{type:"mobile.push.registered"}`. A push carries only the pane name and the
kind of event, in `data`:
`{kind:"awaiting"|"completed"|"dispatch"|"reply", awaitingKind?, eventKind?, state?, deviceId, workspace, paneName}`.
`mobile.push.register` may carry `locale` (`"zh-TW"` or `"en-US"`) for the push text.

## Not in v1

Push notifications, dispatching work, answering prompts, and pane output.
