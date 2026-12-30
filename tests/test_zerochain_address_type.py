import hashlib

import pytest

from azvm.zerochain_address_type import ZeroChainAddressTypeResolver


ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def base58check(prefix, payload_byte=0x42):
    payload = prefix + bytes([payload_byte]) * 20
    checksum = hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    raw = payload + checksum
    number = int.from_bytes(raw, "big")
    encoded = ""
    while number:
        number, remainder = divmod(number, 58)
        encoded = ALPHABET[remainder] + encoded
    leading_zeroes = len(raw) - len(raw.lstrip(b"\x00"))
    return ("1" * leading_zeroes) + encoded


@pytest.mark.parametrize(
    ("network", "prefix", "expected"),
    [
        ("mainnet", bytes((0x1C, 0xB8)), "p2pkh"),
        ("mainnet", bytes((0x1C, 0xBD)), "p2sh"),
        ("testnet", bytes((0x1D, 0x25)), "p2pkh"),
        ("testnet", bytes((0x1C, 0xBA)), "p2sh"),
        ("regtest", bytes((0x1D, 0x25)), "p2pkh"),
        ("regtest", bytes((0x1C, 0xBA)), "p2sh"),
    ],
)
def test_resolver_classifies_exact_zerochain_network_prefixes(network, prefix, expected):
    resolver = ZeroChainAddressTypeResolver(network)
    assert resolver(base58check(prefix)) == expected


def test_resolver_does_not_accept_mainnet_address_on_testnet():
    address = base58check(bytes((0x1C, 0xB8)))
    assert ZeroChainAddressTypeResolver("testnet")(address) is None


def test_resolver_rejects_invalid_checksum():
    address = base58check(bytes((0x1C, 0xB8)))
    replacement = "1" if address[-1] != "1" else "2"
    tampered = address[:-1] + replacement
    assert ZeroChainAddressTypeResolver("mainnet")(tampered) is None


@pytest.mark.parametrize("address", ["", "not-an-address", "zcShieldedAddress", None])
def test_resolver_rejects_invalid_and_shielded_addresses(address):
    assert ZeroChainAddressTypeResolver("mainnet")(address) is None


def test_resolver_rejects_unknown_network():
    with pytest.raises(ValueError, match="zerochain_address_network_unsupported"):
        ZeroChainAddressTypeResolver("devnet")
