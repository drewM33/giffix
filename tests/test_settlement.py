"""Day 5 tests — verifies USDC settlement via Circle Programmable Wallets.

All Circle API calls are mocked; no real credentials or network needed.

Run:
    python -m pytest tests/test_settlement.py -v
"""

from __future__ import annotations

import base64
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.chain.settlement import (
    SettlementResult,
    _encrypt_entity_secret,
    settle,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# A throwaway 2048-bit RSA key pair for testing entity-secret encryption.
# Generated once; the private key is only used to verify decryption in tests.
_TEST_RSA_PUBLIC_KEY_PEM = (
    "-----BEGIN PUBLIC KEY-----\n"
    "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEApwctsPqWW7u9YSPvf30R\n"
    "g5ZVh+hiZPDCXBEzCGkxlevh+YyjeeDBw3wY3/v7IH2lkQttzc4DFcCf2aZB/Khj\n"
    "7KDOH8qlwv6Tbbqv6Z8RFdO9FLC4ZyMG4aYOPfL9KQrAFvgKhMqkxcxiZgrTwwb1\n"
    "88ohDj8FUZmlv7g8t2N+CLo+yb0YVucTcLJfJOZbyijoTHXvAJvqlve13XUdpBLL\n"
    "9AIasncEhXqPF7ycwFzvEdva6iw/hEySwXOwkO/36VCyHiXZs4+9mpe+Sjkb2Zl9\n"
    "WHnqKYhGDIgs4cTC5Npgbk11ts1HQ5A5du4LKOq1+wa2JiD28wy5wKxWeP+tO/iZ\n"
    "EwIDAQAB\n"
    "-----END PUBLIC KEY-----\n"
)

_TEST_ENTITY_SECRET_HEX = "a" * 64  # 32 bytes of 0xAA

_COMPLETE_TX = {
    "transaction": {
        "id": "tx-123",
        "state": "COMPLETE",
        "txHash": "0xdeadbeef",
        "blockchain": "MATIC-AMOY",
    }
}

_INITIATED_TX = {
    "transaction": {
        "id": "tx-123",
        "state": "INITIATED",
    }
}

_FAILED_TX = {
    "transaction": {
        "id": "tx-123",
        "state": "FAILED",
        "errorReason": "INSUFFICIENT_FUNDS",
    }
}


def _mock_config(**overrides):
    """Patch settlement config with reasonable test defaults."""
    defaults = {
        "CIRCLE_API_KEY": "TEST_KEY",
        "CIRCLE_ENTITY_SECRET": _TEST_ENTITY_SECRET_HEX,
        "CIRCLE_COMPANY_WALLET_ID": "wallet-uuid-123",
        "CIRCLE_PAYOUT_ADDRESS": "0x1234567890abcdef",
        "CIRCLE_USDC_TOKEN_ID": "token-uuid-456",
        "SETTLE_ENABLED": True,
    }
    defaults.update(overrides)
    patches = [
        patch(f"backend.chain.settlement.{k}", v)
        for k, v in defaults.items()
    ]
    # Also reset the cached public key so each test starts fresh
    patches.append(patch("backend.chain.settlement._entity_public_key_pem", None))
    return patches


def _apply_patches(patches):
    """Context manager helper that enters all patches."""
    from contextlib import ExitStack
    stack = ExitStack()
    for p in patches:
        stack.enter_context(p)
    return stack


def _mock_httpx_client(responses: list[dict]):
    """Build an AsyncMock httpx.AsyncClient that returns canned responses in order."""
    mock_client = AsyncMock()

    mock_responses = []
    for resp_data in responses:
        mock_resp = MagicMock()
        mock_resp.json.return_value = resp_data
        mock_resp.raise_for_status = MagicMock()
        mock_responses.append(mock_resp)

    call_counter = {"get": 0, "post": 0}

    async def mock_get(*args, **kwargs):
        idx = call_counter["get"]
        call_counter["get"] += 1
        # First GET is the public key, subsequent GETs are transaction polls
        if idx == 0:
            r = MagicMock()
            r.json.return_value = {"data": {"publicKey": _TEST_RSA_PUBLIC_KEY_PEM}}
            r.raise_for_status = MagicMock()
            return r
        # Poll responses start from index 1 in the responses list
        poll_idx = idx - 1
        if poll_idx < len(mock_responses) - 1:
            return mock_responses[poll_idx + 1]
        return mock_responses[-1]

    async def mock_post(*args, **kwargs):
        return mock_responses[0]

    mock_client.get = mock_get
    mock_client.post = mock_post
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)

    return mock_client


# ---------------------------------------------------------------------------
# Entity secret encryption
# ---------------------------------------------------------------------------

def test_encrypt_entity_secret_produces_valid_base64():
    with patch("backend.chain.settlement.CIRCLE_ENTITY_SECRET", _TEST_ENTITY_SECRET_HEX):
        result = _encrypt_entity_secret(_TEST_RSA_PUBLIC_KEY_PEM)
    decoded = base64.b64decode(result)
    # RSA-2048 produces 256-byte ciphertext
    assert len(decoded) == 256


def test_encrypt_entity_secret_different_each_call():
    """OAEP padding is randomized, so two encryptions differ."""
    with patch("backend.chain.settlement.CIRCLE_ENTITY_SECRET", _TEST_ENTITY_SECRET_HEX):
        a = _encrypt_entity_secret(_TEST_RSA_PUBLIC_KEY_PEM)
        b = _encrypt_entity_secret(_TEST_RSA_PUBLIC_KEY_PEM)
    assert a != b


# ---------------------------------------------------------------------------
# settle() — disabled / missing credentials
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_settle_returns_none_when_disabled():
    with patch("backend.chain.settlement.SETTLE_ENABLED", False):
        result = await settle("job-1", "0.01")
    assert result is None


@pytest.mark.asyncio
async def test_settle_returns_none_when_api_key_missing():
    with _apply_patches(_mock_config(CIRCLE_API_KEY=None)):
        result = await settle("job-2", "0.01")
    assert result is None


@pytest.mark.asyncio
async def test_settle_returns_none_when_wallet_id_missing():
    with _apply_patches(_mock_config(CIRCLE_COMPANY_WALLET_ID=None)):
        result = await settle("job-3", "0.01")
    assert result is None


# ---------------------------------------------------------------------------
# settle() — successful transfer
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_settle_success():
    transfer_resp = {"data": {"id": "tx-123"}}
    poll_resp = {"data": _COMPLETE_TX}

    mock_client = _mock_httpx_client([transfer_resp, poll_resp])

    with _apply_patches(_mock_config()), \
         patch("backend.chain.settlement.httpx.AsyncClient", return_value=mock_client), \
         patch("backend.chain.settlement.asyncio.sleep", new_callable=AsyncMock):
        result = await settle("job-ok", "0.50")

    assert result is not None
    assert isinstance(result, SettlementResult)
    assert result.tx_id == "tx-123"
    assert result.tx_hash == "0xdeadbeef"
    assert result.state == "COMPLETE"
    assert result.amount_usdc == "0.50"
    assert result.blockchain == "MATIC-AMOY"


# ---------------------------------------------------------------------------
# settle() — failed transfer
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_settle_raises_on_failure():
    transfer_resp = {"data": {"id": "tx-123"}}
    poll_resp = {"data": _FAILED_TX}

    mock_client = _mock_httpx_client([transfer_resp, poll_resp])

    with _apply_patches(_mock_config()), \
         patch("backend.chain.settlement.httpx.AsyncClient", return_value=mock_client), \
         patch("backend.chain.settlement.asyncio.sleep", new_callable=AsyncMock):
        with pytest.raises(RuntimeError, match="FAILED"):
            await settle("job-fail", "0.01")


# ---------------------------------------------------------------------------
# settle() — poll timeout
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_settle_raises_on_poll_timeout():
    transfer_resp = {"data": {"id": "tx-123"}}
    # Transaction stays in INITIATED forever
    poll_resp = {"data": _INITIATED_TX}

    mock_client = _mock_httpx_client([transfer_resp, poll_resp])

    with _apply_patches(_mock_config()), \
         patch("backend.chain.settlement.httpx.AsyncClient", return_value=mock_client), \
         patch("backend.chain.settlement.asyncio.sleep", new_callable=AsyncMock), \
         patch("backend.chain.settlement._POLL_MAX_SECONDS", 0.01):
        with pytest.raises(TimeoutError, match="terminal state"):
            await settle("job-timeout", "0.01")


# ---------------------------------------------------------------------------
# settle() — polls multiple times then succeeds
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_settle_polls_until_complete():
    """Transaction goes INITIATED → SENT → COMPLETE across multiple polls."""
    transfer_resp = {"data": {"id": "tx-123"}}
    poll_initiated = {"data": {"transaction": {"id": "tx-123", "state": "INITIATED"}}}
    poll_sent = {"data": {"transaction": {"id": "tx-123", "state": "SENT"}}}
    poll_complete = {"data": _COMPLETE_TX}

    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)

    get_call_count = {"n": 0}
    get_responses = [
        # First GET: public key
        MagicMock(json=MagicMock(return_value={"data": {"publicKey": _TEST_RSA_PUBLIC_KEY_PEM}}),
                  raise_for_status=MagicMock()),
        # Poll 1: INITIATED
        MagicMock(json=MagicMock(return_value=poll_initiated), raise_for_status=MagicMock()),
        # Poll 2: SENT
        MagicMock(json=MagicMock(return_value=poll_sent), raise_for_status=MagicMock()),
        # Poll 3: COMPLETE
        MagicMock(json=MagicMock(return_value=poll_complete), raise_for_status=MagicMock()),
    ]

    async def mock_get(*args, **kwargs):
        idx = min(get_call_count["n"], len(get_responses) - 1)
        get_call_count["n"] += 1
        return get_responses[idx]

    async def mock_post(*args, **kwargs):
        r = MagicMock()
        r.json.return_value = transfer_resp
        r.raise_for_status = MagicMock()
        return r

    mock_client.get = mock_get
    mock_client.post = mock_post

    with _apply_patches(_mock_config()), \
         patch("backend.chain.settlement.httpx.AsyncClient", return_value=mock_client), \
         patch("backend.chain.settlement.asyncio.sleep", new_callable=AsyncMock):
        result = await settle("job-multi-poll", "1.00")

    assert result is not None
    assert result.state == "COMPLETE"
    assert result.tx_hash == "0xdeadbeef"
    # Public key fetch + 3 polls = 4 GET calls
    assert get_call_count["n"] == 4
