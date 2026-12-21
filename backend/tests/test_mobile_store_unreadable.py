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
