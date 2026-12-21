"""A paired-phone list or device key file that cannot be read is kept aside,
byte for byte, before anything is written in its place (plan 0-2-59_56ea32,
note g). Every value here is made up per test; nothing is a credential."""

from __future__ import annotations

from agent_team_backend import device_crypto, mobile_pairing


def _aside(path) -> list:
    return sorted(path.parent.glob(f"{path.name}.unreadable-*"))


def test_an_unreadable_list_is_kept_aside_before_pairing_goes_on() -> None:
    path = mobile_pairing.trusted_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    broken = b'{"version": 1, "phones": [{"phoneId": "ph-1", '
    path.write_bytes(broken)
    assert mobile_pairing.trust_rebuilt() is False
    mobile_pairing.add_trusted("ph-2", "Pixel", "A" * 43)
    [aside] = _aside(path)
    assert aside.read_bytes() == broken
    assert [p["phoneId"] for p in mobile_pairing.load_trusted()] == ["ph-2"]
    # The user is told once; dismissed, it stays gone.
    assert mobile_pairing.trust_rebuilt() is True
    mobile_pairing.dismiss_trust_rebuilt()
    assert mobile_pairing.trust_rebuilt() is False
    mobile_pairing.add_trusted("ph-3", "iPhone", "B" * 43)
    assert mobile_pairing.trust_rebuilt() is False and len(_aside(path)) == 1


def test_removing_a_phone_keeps_an_unreadable_list_aside_too() -> None:
    path = mobile_pairing.trusted_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfe broken")
    mobile_pairing.remove_trusted("ph-1")
    [aside] = _aside(path)
    assert aside.read_bytes() == b"\xff\xfe broken"
    assert mobile_pairing.trust_rebuilt() is True


def test_an_unusable_device_key_file_is_kept_aside_before_a_new_key() -> None:
    first = device_crypto.public_key()
    path = device_crypto.keys_path()
    broken = b'{"x25519_private": "not base64"}'
    path.write_bytes(broken)
    assert device_crypto.public_key() != first
    [aside] = _aside(path)
    assert aside.read_bytes() == broken


def test_a_list_that_merely_failed_to_read_is_left_alone(monkeypatch) -> None:
    import pytest

    path = mobile_pairing.trusted_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    good = b'{"version": 1, "phones": [{"phoneId": "ph-1", "e2ePinned": true}]}'
    path.write_bytes(good)
    real = mobile_pairing.secret_files.read_private

    def busy(p, *a, **k):
        if p == path:
            raise OSError(24, "Too many open files")
        return real(p, *a, **k)

    monkeypatch.setattr(mobile_pairing.secret_files, "read_private", busy)
    with pytest.raises(mobile_pairing.TrustStoreUnreadable):
        mobile_pairing.add_trusted("ph-2", "Pixel", "A" * 43)
    with pytest.raises(mobile_pairing.TrustStoreUnreadable):
        mobile_pairing.remove_trusted("ph-1")
    assert path.read_bytes() == good and _aside(path) == []
    assert mobile_pairing.trust_rebuilt() is False
    monkeypatch.setattr(mobile_pairing.secret_files, "read_private", real)
    assert [p["phoneId"] for p in mobile_pairing.load_trusted()] == ["ph-1"]


def test_a_device_key_file_that_merely_failed_to_read_is_left_alone(monkeypatch) -> None:
    import pytest

    first = device_crypto.public_key()
    path = device_crypto.keys_path()
    on_disk = path.read_bytes()
    from agent_team_backend import stat_cache

    stat_cache.clear()
    real = device_crypto.secret_files.read_private

    def denied(p, *a, **k):
        if p == path:
            raise PermissionError(13, "Permission denied")
        return real(p, *a, **k)

    monkeypatch.setattr(device_crypto.secret_files, "read_private", denied)
    with pytest.raises(OSError):
        device_crypto.public_key()
    assert path.read_bytes() == on_disk and _aside(path) == []
    monkeypatch.setattr(device_crypto.secret_files, "read_private", real)
    assert device_crypto.public_key() == first


def test_a_missing_device_key_file_is_not_said_to_be_kept_aside(caplog) -> None:
    device_crypto.keys_path().unlink(missing_ok=True)
    device_crypto._reset_for_test()
    device_crypto.public_key()
    assert "aside" not in caplog.text and _aside(device_crypto.keys_path()) == []


def _dpapi_error(code: int) -> OSError:
    exc = OSError(22, "DPAPI failed")
    exc.winerror = code  # type: ignore[attr-defined]  # as ctypes.WinError sets it
    return exc


def test_a_dpapi_blob_that_will_not_decrypt_is_broken_content(monkeypatch) -> None:
    from agent_team_backend import osplat

    assert osplat.is_content_error(_dpapi_error(13))
    assert osplat.is_content_error(_dpapi_error(0x80090005))
    assert osplat.is_content_error(_dpapi_error(0x80090005 - (1 << 32)))
    assert not osplat.is_content_error(_dpapi_error(5))  # ERROR_ACCESS_DENIED
    assert not osplat.is_content_error(OSError(24, "Too many open files"))

    path = mobile_pairing.trusted_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"NAVIDE-DPAPI-1\nbroken")
    real = mobile_pairing.secret_files.read_private

    def undecryptable(p, *a, **k):
        if p == path:
            raise _dpapi_error(13)
        return real(p, *a, **k)

    monkeypatch.setattr(mobile_pairing.secret_files, "read_private", undecryptable)
    mobile_pairing.add_trusted("ph-2", "Pixel", "A" * 43)
    [aside] = _aside(path)
    assert aside.read_bytes() == b"NAVIDE-DPAPI-1\nbroken"
    assert mobile_pairing.trust_rebuilt() is True


def test_an_undecryptable_device_key_file_is_kept_aside_and_rebuilt(monkeypatch) -> None:
    from agent_team_backend import stat_cache

    device_crypto.public_key()
    path = device_crypto.keys_path()
    on_disk = path.read_bytes()
    stat_cache.clear()
    real = device_crypto.secret_files.read_private
    calls = []

    def undecryptable(p, *a, **k):
        if p == path and not calls:
            calls.append(p)
            raise _dpapi_error(0x80090005)
        return real(p, *a, **k)

    monkeypatch.setattr(device_crypto.secret_files, "read_private", undecryptable)
    assert device_crypto.is_public_key(device_crypto.public_key())
    [aside] = _aside(path)
    assert aside.read_bytes() == on_disk

