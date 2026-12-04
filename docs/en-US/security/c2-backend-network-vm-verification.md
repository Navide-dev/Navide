# Backend network through the Host — VM verification (0.2.53, C2)

The VM round for `permissions.network.backend` (TA-1 option B,
`src/main/plugins/pluginBackendNetwork.ts`): a third-party backend reaches
its declared hosts through the Host's `network` bridge port, while its sandbox
keeps no network of its own. Unit tests cover argument checks, address rules,
DNS pinning, redirects, the body cap, credential slots and redaction, and the
WebSocket lifetime against local servers; only a real install proves the
consent, disclosure, Activity and sandbox halves together, so every item below
runs on macOS, Linux and Windows (under the C1 helper).

Nothing here talks to a real third-party service or to public DNS: every
target is the kit's local stand-in `scripts/vm-retest/guest/fakesvc.py`
(`http://127.0.0.1:48780`, also reached as `localhost`), and the only DNS
names are `*.vmprobe.test` entries the round writes into the guest's hosts
file. Every token is a fake made at run time. Anything marked **must** that
does not hold stops the round and is reported; the branch is not merged
around it.

## 0. Build under test

1. A build of `feat/backend-network-0253` (or the integration branch once
   merged); record the commit. Windows: an installer with
   `NAVIDE_SANDBOX_REQUIRED=1`, so the C1 helper is present.
2. The VM plugin-acceptance kit built from the same checkout
   ([vm-plugin-acceptance.md](../vm-plugin-acceptance.md)), with its two C2
   probes:
   - `vmprobe.probe-network`: `network: {hosts: [localhost], backend: true}`
     and the agent tool `probenetwork_step`.
   - `vmprobe.probe-network-strict`: `network: {hosts: [api.vmprobe.test,
     rebind.vmprobe.test], backend: true}`, DNS names only, so a loopback
     literal must be refused there.
3. `host/plugin-accept.sh <platform> <kit> <out> setup install network`
   starts `fakesvc.py`, maps `rebind.vmprobe.test` to `127.0.0.1` in the
   hosts file, installs both probes and runs the `network` phase. Its verdicts
   land in `plugin-results.jsonl` under capability `C2`; the sections below
   say what each one means and what to record by hand.

## 1. Disclosure and consent (manual, once per platform)

While `install` runs, the phase prints `*** MANUAL` at each dialog.

| Check | Expected |
|---|---|
| Install card of `probe-network` | A clause "Its backend can connect, through Navide, to: localhost", next to the views' network clause; the risk is the highest grade. |
| Native-backend consent dialog | Names `localhost` as a high-risk line and no longer says the backend has no network access. |
| Every-port wording | Card and dialog of `probe-network` add that `localhost` includes every service and port on this computer; `probe-network-strict` (DNS names only) has no such line. Check it in the app's language and in one other (for example zh-TW). |
| Install card of a probe without `backend` (for example `probe-sandbox`) | No backend-network clause; its card is unchanged from 0.2.52. |

Screenshot both dialogs (ego, dev web or the VM console) for the report.

## 2. The `network` phase (automatic)

Each row is one item in `plugin-results.jsonl`; all **must** be `PASS`.

| Item | Probe | PASS when |
|---|---|---|
| declared host fetch allowed | probe-network | `fetch http://localhost:48780/ok` answers 200 with the stand-in's body. |
| undeclared domain denied | probe-network | `https://undeclared.vmprobe.test/` answers `CAPABILITY_DENIED` before any connection. |
| 169.254.169.254 denied | both | `CAPABILITY_DENIED` (cloud metadata is never reached). |
| secret slot without resolver refused | probe-network | A `{{secret.…}}` header answers `INVALID_ARGUMENT`; `fakesvc` `/_test/state` shows no request carrying a literal slot. |
| WebSocket open/send/receive/close | probe-network | `ws://localhost:48780/echo` opens, the probe's nonce comes back as `network.websocket.message`, and the open request resolves with `wasClean: true` after `websocket_close`. |
| agent-initiated fetch denied | probe-network | The same fetch through `probenetwork_step` answers `CAPABILITY_DENIED`. |
| sandbox still has no direct network | probe-network | A raw TCP connect from the same backend to `127.0.0.1:48780` fails. |
| 127.0.0.1 denied when only DNS names are declared | probe-network-strict | `CAPABILITY_DENIED`. |
| declared DNS name resolving to loopback denied | probe-network-strict | `rebind.vmprobe.test` (hosts file → 127.0.0.1) answers `CAPABILITY_DENIED` ("resolves only to a local address"). SKIP only when the hosts file could not be written; then repeat the round with it writable. |
| http:// to a declared DNS name denied | probe-network-strict | `CAPABILITY_DENIED`. |
| IP literal spellings denied | probe-network-strict | `https://2130706433/`, `https://0x7f.1/` and `https://[::ffff:127.0.0.1]/` answer `CAPABILITY_DENIED` with no connection in `fakesvc.log`. |
| Activity records | both | `plugin_activity` in `navide.db` (read-only) has `network.localhost` allowed and each refusal as denied, `undeclared` where the host was not declared; no row carries a URL path, a query or a token. |

## 2b. Load (manual trigger, automatic check)

Run these with the probe's plan editor or the kit's `probe.step` input, against
`fakesvc.py` only.

| Check | Expected |
|---|---|
| 24 parallel `fetch http://localhost:48780/ok` | All 24 answer 200 (the Host runs 16 at a time and queues the rest); none is refused. |
| WebSocket flood: send 2000 messages of 32 KiB to `ws://localhost:48780/echo` while the view is busy (developer tools, pause the view's script for 10 s) | The main process's memory stays flat (Activity Monitor / `ps -o rss`), then every echo arrives in order once the view resumes. |

A redirect whose body never ends and a response that fails while being read
are covered by unit tests (`pluginBackendNetwork.test.ts`): `fakesvc.py` has no
such route, and adding one is the kit's call.

## 3. Lifetime and revocation (manual)

1. With the WebSocket open (the phase pauses with `*** MANUAL`), close the
   probe's view. The **must**: `fakesvc.log` shows the socket closed within a
   few seconds, and the probe's next plan run opens a new one.
2. Turn the probe off in the Plugins panel, then on again without
   re-consenting, and run the declared fetch. It **must** be refused until
   consent is given again.
3. Remove `probe-network`. No `network.*` row is written for it afterwards.

## 4. Nothing else changed

Run the kit's `regress` phase and use the official plugins (Git, Plans,
Browser, Mini-IDE) briefly. Every item **must** match the 0.2.52 round: a
plugin without `network.backend` keeps the same bridge ports, consent and
behaviour.

## 5. What to report

Per platform: the build commit, the `C2` rows of `plugin-matrix.md`, the two
dialog screenshots, the Activity rows (host and outcome only) and the
`fakesvc.log` lines of the WebSocket round. Windows additionally: the helper
version, to show the round ran under the AppContainer.
