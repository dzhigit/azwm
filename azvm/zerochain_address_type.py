"""Network-specific ZeroChain Base58Check transparent address classifier.

Prefixes are taken from zerocurrencycoin/Zero src/chainparams.cpp:
mainnet P2PKH=1c b8, P2SH=1c bd; testnet/regtest P2PKH=1d 25,
P2SH=1c ba. The checksum and payload length are validated before the
classification is returned. Shielded and unknown address formats return None.
"""
from __future__ import annotations

import hashlib
from typing import Literal


_BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_BASE58_INDEX = {char: index for index, char in enumerate(_BASE58_ALPHABET)}
_NETWORK_PREFIXES = {
    "mainnet": {
        "p2pkh": bytes((0x1C, 0xB8)),
        "p2sh": bytes((0x1C, 0xBD)),
    },
    "testnet": {
        "p2pkh": bytes((0x1D, 0x25)),
        "p2sh": bytes((0x1C, 0xBA)),
    },
    "regtest": {
        "p2pkh": bytes((0x1D, 0x25)),
        "p2sh": bytes((0x1C, 0xBA)),
    },
}


class ZeroChainAddressTypeResolver:
    """Classify checksummed transparent addresses for one explicit network."""

    def __init__(self, network: Literal["mainnet", "testnet", "regtest"]):
        if network not in _NETWORK_PREFIXES:
            raise ValueError("zerochain_address_network_unsupported")
        self.network = network
        self._prefixes = _NETWORK_PREFIXES[network]

    @staticmethod
    def _decode_base58check(address: str) -> bytes | None:
        if not isinstance(address, str) or not address:
            return None
        number = 0
        try:
            for char in address:
                number = number * 58 + _BASE58_INDEX[char]
        except KeyError:
            return None

        leading_zeroes = len(address) - len(address.lstrip("1"))
        encoded = (
            number.to_bytes((number.bit_length() + 7) // 8, "big")
            if number else b""
        )
        decoded = (b"\x00" * leading_zeroes) + encoded
        if len(decoded) != 26:
            return None

        payload, checksum = decoded[:-4], decoded[-4:]
        expected = hashlib.sha256(
            hashlib.sha256(payload).digest()
        ).digest()[:4]
        if checksum != expected:
            return None
        if len(payload) != 22:
            return None
        return payload

    def __call__(self, address: str) -> str | None:
        payload = self._decode_base58check(address)
        if payload is None:
            return None
        version = payload[:2]
        for address_type, prefix in self._prefixes.items():
            if version == prefix:
                return address_type
        return None
