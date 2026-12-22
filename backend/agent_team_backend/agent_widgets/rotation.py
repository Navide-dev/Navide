"""Key rotation on this computer (protocol "Key rotation", "Removing").

When a device loses access, ``K`` and the data key pair are replaced; when a
computer is removed, ``R`` and the recovery code are replaced too, in the
same commit. One computer of the account takes the rotation lock, re-seals
the whole store under the new keys, stages it, and commits it all at once.

The new keys are written to an owner-only pending file before the lock is
taken, so an interrupted rotation (a lost connection after ``begin``, a
restart half way through staging, a commit whose answer never came) is
settled from the relay's state on the next try: the stored keyring opening
with the pending keys means the commit went through; otherwise the same keys
are staged again (staging replaces by ``wid``/``kind`` and ``kid``) or, when
another computer moved the epoch on, dropped and never sent again.

Which phones and computers leave is decided on this computer as well as by
the relay: :func:`request` records them, and nothing the relay says takes
them back. A new recovery code made for a commit that replaces ``R`` waits
for the user (:mod:`.recovery`) only once that commit has gone through.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from agent_team_backend import device_signing
from agent_team_backend.applog import app_data_dir
from agent_team_backend.osplat import secret_files

from . import crypto, keys, recovery
from .relay import RelayError, WidgetRelay, current_relay

log = logging.getLogger(__name__)

PENDING_FILENAME = "agent-widget-rotation.pending.json"
LEAVING_FILENAME = "agent-widget-leaving.json"
#: The lock lapses 10 minutes after the last renewal; renew every 2.
RENEW_EVERY_S = 120.0
#: A stage frame stays well under the link's 1 MiB.
STAGE_BATCH_BYTES = 512 * 1024
#: Commit retries under one lock (a phone or computer that started leaving meanwhile, a moved recovery).
_COMMIT_TRIES = 5
#: Several computers hear widget.rotate.needed at once: each waits up to this long before begin.
NEEDED_JITTER_S = 2.0

_lock = asyncio.Lock()


class RotationAborted(Exception):
    """The store does not hold what this computer published (it was tampered
    with): nothing is committed."""


# ---- local files ---------------------------------------------------------------


def pending_path() -> Path:
    return app_data_dir() / PENDING_FILENAME


def leaving_path() -> Path:
    return app_data_dir() / LEAVING_FILENAME


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        doc = json.loads(secret_files.read_private(path).decode("utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        log.warning("agent widgets: %s is unusable (%s)", path.name, type(exc).__name__)
        return None
    return doc if isinstance(doc, dict) else None


def _write_json(path: Path, doc: dict[str, Any]) -> None:
    secret_files.write_private(path, json.dumps(doc).encode("utf-8"))


def local_leaving() -> dict[str, list[str]]:
    doc = _read_json(leaving_path()) or {}
    return {"phones": [p for p in doc.get("phones") or [] if isinstance(p, str)],
            "computers": [c for c in doc.get("computers") or [] if isinstance(c, str)]}


def _record_leaving(phones: list[str], computers: list[str]) -> None:
    held = local_leaving()
    held["phones"] = sorted(set(held["phones"]) | set(phones))
    held["computers"] = sorted(set(held["computers"]) | set(computers))
    _write_json(leaving_path(), held)
    keys.forget_computers(set(held["computers"]))


def _prune_leaving(contents: dict[str, Any]) -> None:
    """After a commit: this computer's own removals that the new keyring no
    longer lists are done and come off the local record. Kept, one that was
    removed and then joined again would be removed once more at the next
    rotation."""
    held = local_leaving()
    listed_computers = {c.get("deviceId") for c in contents.get("computers") or [] if isinstance(c, dict)}
    listed_phones = {p.get("phoneId") for p in contents.get("phones") or [] if isinstance(p, dict)}
    kept = {"phones": [p for p in held["phones"] if p in listed_phones],
            "computers": [c for c in held["computers"] if c in listed_computers]}
    if kept != held:
        _write_json(leaving_path(), kept)


def _raw(key: X25519PrivateKey) -> bytes:
    return key.private_bytes(encoding=serialization.Encoding.Raw, format=serialization.PrivateFormat.Raw,
                             encryption_algorithm=serialization.NoEncryption())


class _Pending:
    """The new keys of one rotation, before and while it is committed."""

    def __init__(self, ke: int, k: bytes, data_private: X25519PrivateKey, r: bytes | None = None,
                 code: str | None = None, recovery_blob: dict[str, Any] | None = None) -> None:
        self.ke, self.k, self.data_private = ke, k, data_private
        #: Only for a commit that replaces R: R', its code and its wrapped blob.
        self.r, self.code, self.recovery_blob = r, code, recovery_blob

    def __repr__(self) -> str:  # never print key material
        return f"_Pending(ke={self.ke}, root={self.r is not None})"

    def save(self) -> None:
        doc: dict[str, Any] = {"ke": self.ke, "k": crypto.b64url(self.k),
                               "dataKey": crypto.b64url(_raw(self.data_private))}
        if self.r is not None:
            doc.update({"r": crypto.b64url(self.r), "code": self.code, "recovery": self.recovery_blob})
        _write_json(pending_path(), doc)

    @classmethod
    def load(cls) -> _Pending | None:
        doc = _read_json(pending_path())
        if doc is None:
            return None
        try:
            ke = doc["ke"]
            if type(ke) is not int or ke < 2:
                raise ValueError("bad epoch")
            r = keys._key32(doc["r"]) if doc.get("r") is not None else None
            if r is not None and (not isinstance(doc.get("recovery"), dict) or not doc.get("code")):
                raise ValueError("a root rotation without its recovery")
            return cls(ke, keys._key32(doc["k"]), X25519PrivateKey.from_private_bytes(keys._key32(doc["dataKey"])),
                       r, recovery.normalize_code(doc["code"]) if r is not None else None,
                       doc.get("recovery") if r is not None else None)
        except (KeyError, TypeError, ValueError):
            log.warning("agent widgets: the pending rotation is incomplete; dropped")
            drop_pending()
            return None


def drop_pending() -> None:
    pending_path().unlink(missing_ok=True)


async def _new_pending(ke: int, replace_r: bool) -> _Pending:
    pending = _Pending(ke, crypto.random_key(), crypto.new_data_key())
    if replace_r:
        await _add_root(pending)
    pending.save()
    return pending


async def _add_root(pending: _Pending) -> None:
    """R', a new recovery code and its blob (a new salt and nonce every time:
    a commit that replaces R never sends the recovery it replaces)."""
    pending.r = crypto.random_key()
    pending.code = recovery.new_recovery_code()
    pending.recovery_blob = await asyncio.to_thread(recovery.wrap_recovery, pending.r, pending.code)


# ---- settling what an earlier attempt left ---------------------------------------


def _committed(pending: _Pending, held: keys.AccountKeys, blobs: dict[str, Any]) -> bool:
    """The stored keyring is this pending rotation's: its epoch, opened with
    the pending R' (or the R it kept), holding the pending K'."""
    keyring = blobs.get("keyring")
    if not isinstance(keyring, dict) or keyring.get("ke") != pending.ke:
        return False
    r = pending.r or held.r
    try:
        contents = crypto.open_keyring(r, keyring)
    except Exception:  # noqa: BLE001 - another R or K: not ours
        return False
    return contents.get("K") == crypto.b64url(pending.k)


async def _settle(relay: WidgetRelay, pending: _Pending, held: keys.AccountKeys, blobs: dict[str, Any]) -> keys.AccountKeys:
    """The commit went through: the new keys become this computer's, the new
    code waits for the user, and writes that waited are sent."""
    r = pending.r or held.r
    fresh = keys._from_stored(blobs, r)  # also checks dataKey and notice against R
    keys.save(fresh)
    contents = crypto.open_keyring(r, blobs["keyring"])
    keys.remember_computers(contents)
    _prune_leaving(contents)
    if pending.code is not None:
        recovery.save_pending_code(pending.code)
    drop_pending()
    if pending.code is not None:
        await keys._mark_recovery_pending(relay, "set")
    await _bump_local_revs(relay)
    return fresh


async def _bump_local_revs(relay: WidgetRelay) -> None:
    """Every re-sealed widget's ``rev`` went up: this computer's records follow,
    so its next update is never answered as older than the store. The waiting
    writes the new epoch already holds come off ``pending``; one made after
    the store was rebuilt stays and goes out above the re-sealed rev."""
    from . import service

    built = _last_revs.pop(id(relay), {})
    floor, consumed = built.get("revs", {}), built.get("consumed", {})
    async with service._write_lock:
        try:
            doc = await asyncio.to_thread(service._load)
        except RuntimeError:
            return
        changed = False
        for widget_id, record in doc["widgets"].items():
            took = consumed.get(widget_id)
            if took is not None and int(record.get("rev", 0)) == took[0]:
                record["pending"] = [kind for kind in record.get("pending") or [] if kind not in took[1]]
                changed = True
            rev = floor.get(widget_id)
            if rev is not None and record.get("pending") and int(record.get("rev", 0)) <= rev:
                record["rev"] = rev + 1
                changed = True
            elif rev is not None and int(record.get("rev", 0)) < rev:
                record["rev"] = rev
                changed = True
        if changed:
            await asyncio.to_thread(service._save, doc)


#: relay → {revs: {widget id: the rev it was re-sealed with}, consumed: {widget id:
#: (local rev, kinds)} of the waiting writes sealed in}, between build and settle.
_last_revs: dict[int, dict[str, Any]] = {}


# ---- building the new epoch --------------------------------------------------------


async def _read_store(relay: WidgetRelay) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    envelopes: list[dict[str, Any]] = []
    values: list[dict[str, Any]] = []
    cursor = 0
    while True:
        page = await relay.sync(cursor)
        envelopes.extend(page.get("envelopes") or [])
        values.extend(page.get("values") or [])
        cursor = int(page.get("cursor") or 0)
        if not page.get("more"):
            return envelopes, values


def _verify_key(text: Any) -> Ed25519PublicKey | None:
    try:
        return Ed25519PublicKey.from_public_bytes(crypto.from_b64url(text))
    except Exception:  # noqa: BLE001 - a malformed key verifies nothing
        return None


def _is_removed(revs: dict[str, int]) -> bool:
    """The phone's rule: a removal counts when its rev is at least the def's and the data's."""
    return "removed" in revs and revs["removed"] >= max(revs.get("def", 0), revs.get("data", 0))


def _rebuild(*, relay: WidgetRelay, held: keys.AccountKeys, contents: dict[str, Any], pending: _Pending,
             envelopes: list[dict[str, Any]], values: list[dict[str, Any]], leaving_computers: set[str],
             own: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The store re-sealed under ``K'``: every widget not removed (a removal
    counts only when its rev is at least that of the widget's def and data,
    as on the phone), signed by a computer on the list (not one that leaves),
    and every value whose key a definition names, sealed to the new data key.

    This computer's writes still waiting (``pending``) are newer than the
    store: they are sealed in place of the rows the store holds (a waiting
    removal leaves the widget out), and settle takes them off ``pending``.
    A kind the store does not hold yet stays waiting and goes out after the
    commit: staging may not hold more rows than the store.
    Each widget is sealed at one more than the highest rev it had, never at
    this computer's clock: a clock ahead would make another computer's next
    update look older than the store."""
    from . import service

    computers = {c["deviceId"]: _verify_key(c.get("signingKey")) for c in contents.get("computers") or []
                 if isinstance(c, dict) and isinstance(c.get("deviceId"), str)
                 and c["deviceId"] not in leaving_computers}
    phones = {f"phone:{p['phoneId']}": _verify_key(p.get("signingKey")) for p in contents.get("phones") or []
              if isinstance(p, dict) and isinstance(p.get("phoneId"), str)}
    latest: dict[str, dict[str, Any]] = {}  # wid → {id, rev, removed, kinds:{kind: inner}}
    dropped = {"other_epoch": 0, "unopened": 0, "bad_signature": 0, "removed_computer": 0, "removed_widget": 0,
               "value_unknown_key": 0, "value_unopened": 0}
    for env in envelopes:
        if env.get("ke") != held.ke:
            dropped["other_epoch"] += 1
            continue
        try:
            inner = crypto.open_envelope(held.k, env)
        except Exception:  # noqa: BLE001 - what does not open under K is the relay's own
            dropped["unopened"] += 1
            continue
        by = str(inner.get("by") or "")
        if by in leaving_computers:
            dropped["removed_computer"] += 1
            continue
        signer = phones.get(by) if env["kind"] == "removed" and by.startswith("phone:") else computers.get(by)
        if signer is None or not crypto.check_signature(signer, env, inner):
            dropped["bad_signature"] += 1
            continue
        entry = latest.setdefault(env["wid"], {"id": inner["id"], "revs": {}, "kinds": {}})
        if int(env["rev"]) >= entry["revs"].get(env["kind"], -1):
            entry["revs"][env["kind"]] = int(env["rev"])
            entry["kinds"][env["kind"]] = inner
    # What this computer published and the relay should still hold.
    for widget_id, record in own.items():
        if record.get("pending") or record.get("removed"):
            continue
        entry = latest.get(crypto.widget_hid(held.k, widget_id))
        if entry is None or max(entry["revs"].values()) < int(record.get("rev", 0)):
            raise RotationAborted(widget_id)
    consumed: dict[str, tuple[int, list[str]]] = {}  # widget id → (its local rev, the kinds sealed)
    for widget_id, record in own.items():
        waiting = list(record.get("pending") or [])
        entry = latest.get(crypto.widget_hid(held.k, widget_id))
        if not waiting or entry is None:
            continue
        rev = int(record.get("rev", 0))
        if record.get("removed"):
            consumed[widget_id] = (rev, waiting)
            entry.update({"revs": {"removed": max(rev, *entry["revs"].values())}, "kinds": {}})
            continue
        held_kinds = [kind for kind in waiting if kind in entry["kinds"] and kind != "removed"]
        if held_kinds:
            consumed[widget_id] = (rev, held_kinds)
        for kind in held_kinds:
            entry["revs"][kind] = rev
            entry["kinds"][kind] = {"body": service._body(kind, record), "agent": record.get("agent", "")}
    me = relay.device_id()
    signer = device_signing.private_key()
    new_envelopes: list[dict[str, Any]] = []
    revs: dict[str, int] = {}
    data_refs: dict[str, str] = {}  # old kid → key
    for entry in latest.values():
        if _is_removed(entry["revs"]):
            dropped["removed_widget"] += 1
            continue
        kinds = {kind: inner for kind, inner in entry["kinds"].items() if kind != "removed"}
        if not kinds:
            continue
        rev = max(entry["revs"].values()) + 1
        revs[entry["id"]] = rev
        for kind, inner in sorted(kinds.items()):
            new_envelopes.append(crypto.seal_envelope(
                k=pending.k, ke=pending.ke, kind=kind, rev=rev, widget_id=entry["id"], body=str(inner["body"]),
                by=me, agent=str(inner.get("agent") or ""), signer=signer))
            if kind == "def":
                try:
                    ref = json.loads(inner["body"]).get("dataRef")
                except (ValueError, AttributeError):
                    ref = None
                if isinstance(ref, str) and ref.startswith("kv:"):
                    data_refs[crypto.hid(held.k, ref)] = ref
    _last_revs[id(relay)] = {"revs": revs, "consumed": consumed}
    pub = crypto.data_key_public(pending.data_private)
    new_values: list[dict[str, Any]] = []
    for val in values:
        ref = data_refs.get(val.get("kid"))
        if val.get("ke") != held.ke or ref is None:
            dropped["value_unknown_key"] += 1  # its kid cannot be worked out under K'
            continue
        try:
            plain = crypto.open_value(held.data_private, val)
        except Exception:  # noqa: BLE001 - a value that does not open is dropped
            dropped["value_unopened"] += 1
            continue
        new_values.append(crypto.seal_value(pub=pub, kid=crypto.hid(pending.k, ref), ke=pending.ke,
                                            rev=val["rev"], plain=plain))
    if any(dropped.values()):
        # Counts and reasons only: never an id, a key or any content.
        log.info("agent widgets: rotation to epoch %d leaves out %s", pending.ke,
                 ", ".join(f"{n} {why}" for why, n in dropped.items() if n))
    return new_envelopes, new_values


def _commit_frame(*, relay: WidgetRelay, held: keys.AccountKeys, contents: dict[str, Any], pending: _Pending,
                  blobs: dict[str, Any], leaving_phones: set[str], leaving_computers: set[str],
                  counts: dict[str, int]) -> tuple[dict[str, Any], list[str]]:
    """The commit for the staged rows, and the computers that get no rootGrant
    (no ``xpub`` on the keyring) and so need the new recovery code."""
    me = relay.device_id()
    r_new = pending.r or held.r
    assert r_new is not None
    my_signing = keys.pairing_public_key()
    entries: list[dict[str, Any]] = []
    for c in contents.get("computers") or []:
        if not isinstance(c, dict) or not isinstance(c.get("deviceId"), str) or c["deviceId"] in leaving_computers \
                or c["deviceId"] == me or not isinstance(c.get("signingKey"), str):
            continue
        entry = {k: c[k] for k in ("deviceId", "signingKey", "xpub") if k in c}
        if isinstance(entry.get("xpub"), str):  # a v2 cert binds the xpub; an entry without one gets none
            entry["cert"] = crypto.computer_cert(r_new, pending.ke, c["deviceId"], c["signingKey"], entry["xpub"])
        entries.append(entry)
    my_xpub = keys.computer_exchange_public()
    my_cert = crypto.computer_cert(r_new, pending.ke, me, my_signing, my_xpub)
    entries.append({"deviceId": me, "signingKey": my_signing, "xpub": my_xpub, "cert": my_cert})
    phones = [p for p in contents.get("phones") or []
              if isinstance(p, dict) and isinstance(p.get("phoneId"), str) and p["phoneId"] not in leaving_phones]
    # The keyring's removed computers (protocol "Computers on the keyring"): those leaving now are added
    # after the earlier ones. A computer on the new list (this one, or one removed and joined again) is
    # never on it, or a relay that took it back would refuse every grant as removed_listed.
    listed = {e["deviceId"] for e in entries}
    prior = contents.get("removed") if isinstance(contents.get("removed"), list) else []
    removed = [d for d in crypto.add_removed([d for d in prior if isinstance(d, str)], leaving_computers)
               if d not in listed]
    keyring = crypto.seal_keyring(r_new, pending.ke, {"K": crypto.b64url(pending.k), "computers": entries,
                                                      "phones": phones, "removed": removed})
    account_pub = crypto.ed25519_public(crypto.account_signing_key(r_new))
    grant_by = my_cert
    signer = device_signing.private_key()
    grants = []
    for p in phones:
        try:
            grant = crypto.key_grant(k=pending.k, ke=pending.ke, device_id=me, phone_id=p["phoneId"],
                                     req_id=f"rotate:{pending.ke}", xpub=p.get("xpub"),
                                     account_sign_pub=account_pub,
                                     removed=removed, signer=signer)
        except (ValueError, TypeError):
            log.warning("agent widgets: a phone on the keyring has no usable exchange key; it asks for K again")
            continue
        grant["grantBy"] = grant_by
        grants.append({"phoneId": p["phoneId"], "grant": grant})
    frame: dict[str, Any] = {
        "ke": pending.ke, "keyring": keyring,
        "dataKey": crypto.seal_data_key(pending.k, pending.ke, pending.data_private),
        "dataKeyNotice": crypto.data_key_notice(r_new, pending.ke, crypto.data_key_public(pending.data_private)),
        "grants": grants, "counts": counts, "computers": [e["cert"] for e in entries if "cert" in e],
    }
    unreached: list[str] = []
    if pending.r is not None:
        root_grants = []
        for e in entries:
            if e["deviceId"] == me:
                continue
            if not e.get("xpub"):
                unreached.append(e["deviceId"])
                continue
            try:
                root_grants.append(crypto.seal_root_grant(r=pending.r, ke=pending.ke, device_id=e["deviceId"],
                                                          xpub=e["xpub"], signer=signer))
            except (ValueError, TypeError):
                unreached.append(e["deviceId"])
        current = blobs.get("recovery")
        frame["root"] = {"recovery": pending.recovery_blob,
                         "recoveryBase": current.get("nonce") if isinstance(current, dict) else None,
                         "removed": sorted(leaving_computers), "rootGrants": root_grants}
    return frame, unreached


async def _stage(relay: WidgetRelay, ke: int, envelopes: list[dict[str, Any]], values: list[dict[str, Any]],
                 renew: Any) -> dict[str, int]:
    rows: list[tuple[str, dict[str, Any]]] = [("envelopes", e) for e in envelopes] + [("values", v) for v in values]
    batch: dict[str, list[dict[str, Any]]] = {"envelopes": [], "values": []}
    size = 0
    staged = {"envelopes": 0, "values": 0}
    for name, row in rows:
        row_size = len(json.dumps(row, separators=(",", ":")))
        if size and size + row_size > STAGE_BATCH_BYTES:
            await renew()
            staged = await relay.rotate_stage({"ke": ke, **batch})
            batch, size = {"envelopes": [], "values": []}, 0
        batch[name].append(row)
        size += row_size
    if size or not rows:
        await renew()
        staged = await relay.rotate_stage({"ke": ke, **batch})
    return {"envelopes": int(staged.get("envelopes", 0)), "values": int(staged.get("values", 0))}


# ---- the rotation ------------------------------------------------------------------


async def rotate(relay: WidgetRelay | None = None, *, force: bool = False) -> dict[str, Any]:
    """Settle any rotation an earlier attempt left, then rotate if one is
    needed (or, with ``force``, in any case: a relay that refused a grant as
    ``removed_listed`` learns the keyring's computers from the commit). Returns ``{status, ke?, unreached?}``, ``status`` one of
    ``not_needed``, ``committed`` (this computer committed, or found its
    earlier commit went through), ``busy`` (another computer holds the lock),
    ``lock_lost``, ``revoked`` (this computer was removed). Raises
    :class:`keys.NeedsRecoveryCode` when this computer cannot open the
    account's keys, :class:`RotationAborted` for a tampered store, and
    :class:`RelayError` for a refusal it cannot settle (the pending keys stay
    for the next try)."""
    relay = relay or current_relay()
    if relay is None:
        return {"status": "no_relay"}
    async with _lock:
        try:
            out = await _rotate(relay, force=force)
            if out["status"] == "conflict":
                # A relay that granted the lock twice gains nothing but a delay:
                # take what it holds and rotate once more, to the next epoch.
                held = keys.load()
                if held is not None:
                    await keys.refresh(relay, held)
                out = await _rotate(relay, force=True)
            return out
        except RelayError as exc:
            if exc.code == "REVOKED":
                drop_pending()
                return {"status": "revoked"}
            raise


async def _rotate(relay: WidgetRelay, force: bool = False) -> dict[str, Any]:
    held = keys.load()
    if held is None or held.r is None:
        raise keys.NeedsRecoveryCode()
    blobs = await relay.keys_get()
    pending = _Pending.load()
    if pending is not None:
        if _committed(pending, held, blobs):
            held = await _settle(relay, pending, held, blobs)
            pending = None
            settled = True
        else:
            settled = False
            stored_ke = (blobs.get("keyring") or {}).get("ke")
            if stored_ke != pending.ke - 1:
                drop_pending()  # another computer moved the epoch on: these keys were never committed
                pending = None
    else:
        settled = False
    keyring = blobs.get("keyring")
    if not keyring:
        return {"status": "not_needed"}
    if keyring.get("ke") != held.ke:
        held = await keys.refresh(relay, held)
        blobs = await relay.keys_get()
        keyring = blobs["keyring"]
    contents = crypto.open_keyring(held.r, keyring)
    keys.remember_computers(contents)
    status = await relay.rotate_status()
    mine = local_leaving()
    leaving_phones = set(status.get("leaving") or []) | set(mine["phones"])
    listed_computers = {c.get("deviceId") for c in contents.get("computers") or [] if isinstance(c, dict)}
    listed_phones = {p.get("phoneId") for p in contents.get("phones") or [] if isinstance(p, dict)}
    # This computer's own removals count while the keyring (sealed under R, which
    # the relay cannot make) still lists them; once a commit dropped them they are
    # done. The relay cannot take one back: it can only add to the list.
    leaving_computers = set(status.get("leavingComputers") or []) | (set(mine["computers"]) & listed_computers)
    keys.forget_computers(leaving_computers | set(mine["computers"]))
    needed = (force or bool(status.get("needed")) or pending is not None or bool(leaving_phones & listed_phones)
              or bool(leaving_computers & listed_computers))
    if not needed:
        return {"status": "committed", "ke": held.ke} if settled else {"status": "not_needed"}
    ke = int(keyring["ke"]) + 1
    if pending is None:
        pending = await _new_pending(ke, replace_r=bool(leaving_computers))
    elif leaving_computers and pending.r is None:
        await _add_root(pending)  # a computer started leaving since these keys were made
        pending.save()
    try:
        await relay.rotate_begin(ke)
    except RelayError as exc:
        if exc.code == "BUSY":
            return {"status": "busy"}
        raise
    return await _run_locked(relay, held, blobs, contents, pending, leaving_phones, leaving_computers)


async def _run_locked(relay: WidgetRelay, held: keys.AccountKeys, blobs: dict[str, Any], contents: dict[str, Any],
                      pending: _Pending, leaving_phones: set[str], leaving_computers: set[str]) -> dict[str, Any]:
    last_renew = [time.monotonic()]

    async def renew() -> None:
        if time.monotonic() - last_renew[0] >= RENEW_EVERY_S:
            await relay.rotate_renew()
            last_renew[0] = time.monotonic()

    from . import service

    try:
        own = (await asyncio.to_thread(service._load))["widgets"]
    except RuntimeError as exc:
        raise RotationAborted("the local widget store is unreadable") from exc
    envelopes, values = await _read_store(relay)
    new_envelopes, new_values = _rebuild(relay=relay, held=held, contents=contents, pending=pending,
                                         envelopes=envelopes, values=values, leaving_computers=leaving_computers,
                                         own=own)
    counts = await _stage(relay, pending.ke, new_envelopes, new_values, renew)
    for _attempt in range(_COMMIT_TRIES):
        frame, unreached = _commit_frame(relay=relay, held=held, contents=contents, pending=pending, blobs=blobs,
                                         leaving_phones=leaving_phones, leaving_computers=leaving_computers,
                                         counts=counts)
        await renew()
        try:
            await relay.rotate_commit(frame)
        except RelayError as exc:
            details = exc.details or {}
            if exc.code == "BAD_REQUEST" and "leaving" in details:
                leaving_phones |= set(details["leaving"])
                continue
            if exc.code == "BAD_REQUEST" and "leavingComputers" in details:
                leaving_computers |= set(details["leavingComputers"])  # never fewer than this computer decided
                if leaving_computers and pending.r is None:
                    await _add_root(pending)
                    pending.save()
                continue
            if exc.code == "BAD_REQUEST" and "removedComputers" in details:
                # computers and root.removed come from one set here, so the same
                # inputs would only fail again: fail, and the next try reads afresh.
                log.warning("agent widgets: the commit listed %d removed computer(s)",
                            len(details["removedComputers"]))
                raise
            if exc.code == "BAD_REQUEST" and details.get("reason") == "recovery_replayed":
                # as for a recovery put: logged, not tried again, the pending rotation kept
                log.warning("agent widgets: the relay refused the new recovery as replayed")
                return {"status": "failed", "reason": "recovery_replayed"}
            if exc.code == "BAD_REQUEST" and "staged" in details:
                counts = await _stage(relay, pending.ke, new_envelopes, new_values, renew)
                continue
            if exc.code == "KEYRING_CHANGED":
                blobs = await relay.keys_get()  # the recovery the new one replaces moved
                continue
            if exc.code == "LOCK_LOST":
                latest = await relay.keys_get()
                if _committed(pending, held, latest):
                    break
                drop_pending()
                return {"status": "lock_lost"}
            raise  # an answer that never came stays pending: the next try reads whether it landed
        break
    else:
        raise RelayError("BAD_REQUEST", details={"reason": "commit_retries"})
    latest = await relay.keys_get()
    if not _committed(pending, held, latest):
        # Another K under our epoch (a relay that granted the lock twice): leave
        # the pending keys for the next try, which drops them and rotates again.
        log.warning("agent widgets: the stored keyring is not the one this computer committed")
        drop_pending()
        return {"status": "conflict"}  # the caller rotates again to the next epoch
    fresh = await _settle(relay, pending, held, latest)
    await _flush()
    out: dict[str, Any] = {"status": "committed", "ke": fresh.ke}
    if unreached:
        out["unreached"] = unreached
    return out


async def _flush() -> None:
    from . import service

    try:
        await service.flush()
    except Exception as exc:  # noqa: BLE001 - writes still waiting go with the next flush
        log.info("agent widgets: flush after rotation failed (%s)", type(exc).__name__)


# ---- entry points --------------------------------------------------------------------


async def request(*, leaving_phones: tuple[str, ...] | list[str] = (),
                  leaving_computers: tuple[str, ...] | list[str] = (),
                  relay: WidgetRelay | None = None) -> dict[str, Any]:
    """This computer unpaired or revoked a phone, or removed another computer:
    record who leaves (for good) and rotate now if a relay is linked."""
    _record_leaving(list(leaving_phones), list(leaving_computers))
    return await _try(relay or current_relay())


#: A rotation that failed (or found the lock taken) is tried again after these
#: waits, then on every link up and every widget.rotate.needed.
RETRY_DELAYS_S = (60.0, 300.0, 900.0)
#: A failure no retry can mend here: the user has to act (the recovery code).
_NO_RETRY = ("revoked", "needs_recovery_code", "recovery_replayed")
_retry: dict[str, Any] = {"attempt": 0, "task": None}


async def _try(relay: WidgetRelay | None, *, scheduled: bool = False) -> dict[str, Any]:
    if relay is None:
        return {"status": "no_relay"}
    try:
        out = await rotate(relay)
    except keys.NeedsRecoveryCode:
        out = {"status": "failed", "reason": "needs_recovery_code"}
    except (RotationAborted, RelayError, ValueError, OSError) as exc:
        reason = getattr(exc, "code", type(exc).__name__)
        log.warning("agent widgets: rotation not done (%s)", reason)
        out = {"status": "failed", "reason": reason}
    if out["status"] in ("failed", "busy", "lock_lost") and out.get("reason") not in _NO_RETRY:
        _schedule_retry(relay, scheduled)
    elif out["status"] not in ("failed", "busy", "lock_lost"):
        _retry["attempt"] = 0
    return out


def _schedule_retry(relay: WidgetRelay, scheduled: bool) -> None:
    """One retry waiting at a time; at most len(RETRY_DELAYS_S) in a row,
    counted again from the first after a link up or a success."""
    task = _retry["task"]
    if task is not None and not task.done() and not scheduled:
        return
    attempt = _retry["attempt"]
    if attempt >= len(RETRY_DELAYS_S):
        log.warning("agent widgets: rotation retries used up; trying again on the next connection")
        return
    _retry["attempt"] = attempt + 1

    async def later() -> None:
        await asyncio.sleep(RETRY_DELAYS_S[attempt])
        await _try(current_relay(), scheduled=True)  # the link may have changed, or be gone, since

    _retry["task"] = asyncio.get_running_loop().create_task(later())


async def on_rotate_needed(payload: dict[str, Any], relay: WidgetRelay | None = None) -> dict[str, Any]:
    """``widget.rotate.needed``: every connected computer hears it; a short
    random wait keeps them from all asking for the lock at once."""
    await asyncio.sleep(random.uniform(0, NEEDED_JITTER_S))
    return await _try(relay or current_relay())


async def on_rotated(payload: dict[str, Any], relay: WidgetRelay | None = None) -> dict[str, Any]:
    """``widget.rotated {ke, cursor, rootChanged?}``: take the new keys (with
    ``R``, or ``R'`` from this computer's rootGrant), then send what waited."""
    relay = relay or current_relay()
    held = keys.load()
    if relay is None or held is None:
        return {"status": "no_keys"}
    ke = payload.get("ke") if isinstance(payload, dict) else None
    if type(ke) is int and ke <= held.ke:
        return {"status": "current", "ke": held.ke}
    async with _lock:
        try:
            fresh = await keys.refresh(relay, held)
        except keys.NeedsRecoveryCode:
            return {"status": "needs_recovery_code"}
        except (RelayError, ValueError) as exc:
            log.warning("agent widgets: reading the new keys failed (%s)", getattr(exc, "code", type(exc).__name__))
            return {"status": "failed"}
    await _flush()
    return {"status": "updated", "ke": fresh.ke}


async def on_link_up(relay: WidgetRelay | None = None) -> dict[str, Any]:
    """The link came up: settle an interrupted rotation, take keys that moved
    on while this computer was away, and rotate if the relay says so."""
    relay = relay or current_relay()
    held = keys.load()
    if relay is None or held is None:
        return {"status": "no_keys"}
    await keys.resend_owed_mark(relay)
    _retry["attempt"] = 0
    return await _try(relay)


def _reset_for_test() -> None:
    drop_pending()
    leaving_path().unlink(missing_ok=True)
    _last_revs.clear()
    task = _retry["task"]
    if task is not None and not task.done():
        task.cancel()
    _retry.update({"attempt": 0, "task": None})
