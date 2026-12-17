# Mobile client protocol (v1)

What the phone sends and expects. JSON text frames over one WebSocket.

## Pairing

1. The desktop shows a QR code:
   `navide://pair?v=1&d=<desktopId>&k=<desktopKey>&n=<desktopNonce>&c=<code>&name=<computer name>`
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
- Unpairing on the phone: for each paired computer the phone sends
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
  After `accepted` the relay ends the phone's credential (a later `hello`
  gets 4401) and closes the connection with code 1000, reason `unpaired`,
  without `mobile.revoked`.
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
phone is offline are pushed and sent after the next `mobile.ready`.
The phone answers every `mobile.reply` with `{type:"mobile.reply.ack", replyId}`,
including one it already has: a reply is kept and sent again after each
`mobile.ready` until it is acknowledged (and pushed if not acknowledged within
60 s), so the phone keeps only one copy per `replyId`. The ack has no answer; one
without a `replyId` gets `{type:"error", code:"bad_request"}`.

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
A new confirmation card (Settings) is pushed once with `data` `{kind:"confirm", deviceId}` only.
`mobile.push.register` may carry `locale` (`"zh-TW"` or `"en-US"`) for the push text.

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

`{type:"mobile.settings.get", reqId, deviceId, ids:[id]}` →
`{type:"mobile.settings.values", reqId, deviceId, rev, items:[{id, value, writable, rows?}]}`
re-reads some items (at most 50 ids).

The computer pushes
`{type:"mobile.settings.changed", deviceId, rev, items:[{id, value, writable, rows?}]}`
whenever a value changes anywhere (the window, an agent, another phone).
`rev` increases with every change; a phone that sees a gap, or reconnects,
sends `mobile.settings.list` again. The catalog is not pushed unasked.

### Signed views

The relay forwards the catalog and values without checking them, so the
computer signs what the phone will show. `mobile.settings.catalog`,
`mobile.settings.values` and `mobile.settings.changed` carry, instead of
their other fields, `body` and `sig`:

- `body` is the frame's content as JSON text: `{rev, sections}` for the
  catalog, `{rev, items}` for values and changed.
- `sig` is the computer's Ed25519 signature (the key from the pairing link,
  base64url) over
  `navide/mobile-settings-view/v1, verb, deviceId, phoneId, reqId, sha256hex(body)`
  joined with `\n`, where `verb` is the frame's `type`, `phoneId` is the
  receiving phone's own id and `reqId` is `""` for `changed`. `body` is hashed
  exactly as received.
- `rev` never goes back, across restarts of the computer too (it is at least
  the computer's clock in milliseconds).

The phone verifies `sig` (with its own `phoneId`) before parsing `body`, and
drops a frame that fails. It takes a catalog or values only as the answer to
a `reqId` it is still waiting for, and a `changed` only when its `rev` is
higher than any `rev` it has taken from that computer. Labels,
`confirmText`, options and read-only state are shown only from a verified
`body`; when nothing verified is at hand the settings of that computer are not
shown, only "Can't confirm this computer's settings" (zh-TW
「無法確認這台電腦的設定內容」). The key is the one the phone pinned when it
paired, never one sent later.

### Changing a setting

Phone → `{type:"mobile.settings.set", reqId, deviceId, id, rowId, valueJson, sentAt, sig}`

- `valueJson` is the new value as JSON text (`true`, `30`, `"auto"`,
  `null`, `["r2","r1"]` for a new row order); `rowId` is `""` outside a list.
  Examples: `{id:"cli_profiles.label", rowId:"r1", valueJson:"\"Work\""}` renames
  row r1; `{id:"cli_profiles", rowId:"", valueJson:"[\"r2\",\"r1\"]"}` reorders.
- `sig` is over
  `navide/mobile-settings-set/v1, reqId, phoneId, deviceId, id, rowId, sentAt, sha256hex(valueJson)`.
  `valueJson` (and `argsJson` below) is hashed exactly as sent, never
  re-serialized: `"中"` and `"\u4e2d"` hash differently.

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

Phone → `{type:"mobile.settings.action", reqId, deviceId, actionId, rowId, argsJson, sentAt, sig}`
(`argsJson` `"{}"` unless the action says otherwise), `sig` over
`navide/mobile-settings-action/v1, reqId, phoneId, deviceId, actionId, rowId, sentAt, sha256hex(argsJson)`.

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
`argsJson`, it is covered by `sig`.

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
sent again after `mobile.ready`; `{type:"mobile.confirm.cleared", deviceId, confirmId, outcome}`
(`outcome` `approved`, `rejected`, `expired`, `decided_elsewhere`) removes one.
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
  joined with `\n`. Sent to every trusted phone (no `phoneId`). A card that
  changes what the computer trusts (pairing, devices, keys…), one kept to the
  window, one kept to a direct chat, and one with more than 40 items are not
  sent; they stay in the window and the chat. Share links and secrets in the
  words are cut or masked before sending: a link never reaches the phone.
  When the request is decided in the window or in a chat, the phones get
  `mobile.confirm.cleared` with `decided_elsewhere`, or `expired` when it
  lapsed. A change card with more than one item carries `selectable:true`:
  the phone may let the user untick items before approving.

Phone → `{type:"mobile.confirm.answer", reqId, deviceId, confirmId, decision, sentAt, sig, selected?}`
with `decision` `"approve"` or `"reject"`, `sig` over
`navide/mobile-confirm/v1, confirmId, phoneId, deviceId, decision, sentAt, confirmDigest`,
`confirmDigest = sha256hex(title + "\n" + body + "\n" + items.map(id + "\t" + label).join("\n") + "\n" + expiresAt)`.
`expiresAt` is written in decimal milliseconds; with no items the joined part
is empty and both newlines stay (`title\nbody\n\nexpiresAt`).
The computer rebuilds the digest from the card it sent and refuses any other.

`selected` (only on a `selectable` card, only with `"approve"`): the item ids
to carry out, at least one, no repeats, each one of the card's. Left out,
every item is approved. With it, `sig` is over
`navide/mobile-confirm/v2, confirmId, phoneId, deviceId, decision, sentAt, confirmDigest, selected.join(",")`
(ids in the order sent). Anything else is refused with `bad_request`.

Test vectors for the three signatures:
`apps/android/app/src/test/resources/settings-signing-vectors.json`, made by
the reference `apps/mobile/src/features/settings/signing.ts` with a fake seed.

Reply: `{type:"mobile.confirm.answer.result", reqId, confirmId, state, reason?}`
with `state` `approved`, `rejected`, `gone` (already decided or expired) or
`refused` (`stale`, `replay`, `changed`, `bad_signature`, `bad_request`, or
`failed`: approved, but the change could not be carried out).

### Errors from the computer

`{type:"error", code, reqId}` comes only from the relay (`desktop_offline`,
`rate_limited`, `bad_request`, …). An error found by the computer is carried
in that request's own result frame: `error` with a code, next to the empty or
partial result, e.g. `{type:"mobile.dispatch.statuses", deviceId, reqId,
items:[], error:"bad_request"}`. `mobile.settings.values` for unknown ids has
an empty `items`.

### Checks on every signed frame

As for dispatch and answers: the signature by the phone's pairing key,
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
`cli_profiles.delete`). All new to the checked list.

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
than one). Adding, renaming or deleting a category is the window's.

**webhooks** — each trigger on/off (`webhook.trigger.enable`). New; on is b,
off is a.

**channels** — connection switch (`channels.set_global_enabled`; on b, off a),
messages per minute (`channels.chat_rate_max`, b, lower = a), each bot on/off
(`channels.set_enabled`; on b, off a), rename (a), remove (b, card always),
bindings list with unbind (b) and mirror detail (a,
`channels.set_binding_options`).

**sharing** — share links: list, revoke (a, `share.revoke`), create (action,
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

## Not in v1

Push notifications, dispatching work, answering prompts, and pane output.
