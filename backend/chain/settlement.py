"""USDC settlement via Circle Programmable Wallets.

Transfers a flat fee from the company wallet to a payout address after
the GIF is rendered.  Gracefully returns None when credentials are missing
so dev environments without Circle keys still work.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from dataclasses import dataclass
from uuid import uuid4

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from backend.config import (
    CIRCLE_API_KEY,
    CIRCLE_COMPANY_WALLET_ID,
    CIRCLE_ENTITY_SECRET,
    CIRCLE_PAYOUT_ADDRESS,
    CIRCLE_USDC_TOKEN_ID,
    SETTLE_ENABLED,
)

logger = logging.getLogger(__name__)

CIRCLE_BASE = "https://api.circle.com"

_TERMINAL_STATES = frozenset({
    "COMPLETE", "FAILED", "CANCELLED", "DENIED",
})

_POLL_MAX_SECONDS = 60
_POLL_INITIAL_INTERVAL = 1.0
_POLL_BACKOFF_FACTOR = 2.0

# Cached after first fetch so we only hit the endpoint once per process.
_entity_public_key_pem: str | None = None


@dataclass
class SettlementResult:
    tx_id: str
    tx_hash: str | None
    state: str
    amount_usdc: str
    blockchain: str | None


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {CIRCLE_API_KEY}",
        "Content-Type": "application/json",
    }


async def _fetch_entity_public_key(client: httpx.AsyncClient) -> str:
    """Fetch Circle's RSA public key for entity-secret encryption (cached)."""
    global _entity_public_key_pem  # noqa: PLW0603
    if _entity_public_key_pem is not None:
        return _entity_public_key_pem

    resp = await client.get(
        f"{CIRCLE_BASE}/v1/w3s/config/entity/publicKey",
        headers=_headers(),
    )
    resp.raise_for_status()
    _entity_public_key_pem = resp.json()["data"]["publicKey"]
    return _entity_public_key_pem


def _encrypt_entity_secret(public_key_pem: str) -> str:
    """RSA-OAEP encrypt the entity secret and return base64-encoded ciphertext."""
    pub_key = serialization.load_pem_public_key(public_key_pem.encode())
    secret_bytes = bytes.fromhex(CIRCLE_ENTITY_SECRET)  # type: ignore[arg-type]
    ciphertext = pub_key.encrypt(  # type: ignore[union-attr]
        secret_bytes,
        padding.OAEP(
            mgf=padding.MGF1(algorithm=hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=None,
        ),
    )
    return base64.b64encode(ciphertext).decode()


async def _create_transfer(
    client: httpx.AsyncClient,
    amount_usdc: str,
    entity_cipher: str,
) -> dict:
    """POST a USDC transfer and return the response data."""
    body = {
        "idempotencyKey": str(uuid4()),
        "entitySecretCiphertext": entity_cipher,
        "walletId": CIRCLE_COMPANY_WALLET_ID,
        "destinationAddress": CIRCLE_PAYOUT_ADDRESS,
        "tokenId": CIRCLE_USDC_TOKEN_ID,
        "amounts": [amount_usdc],
        "feeLevel": "MEDIUM",
    }
    resp = await client.post(
        f"{CIRCLE_BASE}/v1/w3s/developer/transactions/transfer",
        headers=_headers(),
        json=body,
    )
    resp.raise_for_status()
    return resp.json()["data"]


async def _poll_transaction(client: httpx.AsyncClient, tx_id: str) -> dict:
    """Poll until the transaction reaches a terminal state."""
    elapsed = 0.0
    interval = _POLL_INITIAL_INTERVAL

    while elapsed < _POLL_MAX_SECONDS:
        await asyncio.sleep(interval)
        elapsed += interval

        resp = await client.get(
            f"{CIRCLE_BASE}/v1/w3s/transactions/{tx_id}",
            headers=_headers(),
        )
        resp.raise_for_status()
        tx = resp.json()["data"]["transaction"]
        state = tx.get("state", "")
        logger.info("[settle] tx %s state=%s (%.0fs elapsed)", tx_id, state, elapsed)

        if state in _TERMINAL_STATES:
            return tx

        interval = min(interval * _POLL_BACKOFF_FACTOR, 8.0)

    raise TimeoutError(f"Transaction {tx_id} did not reach terminal state within {_POLL_MAX_SECONDS}s")


async def settle(job_id: str, amount_usdc: str) -> SettlementResult | None:
    """Transfer USDC for a completed job.

    Returns None if settlement is disabled or credentials are missing.
    """
    if not SETTLE_ENABLED:
        logger.info("[%s] settlement disabled (SETTLE_ENABLED=false)", job_id)
        return None

    missing = []
    if not CIRCLE_API_KEY:
        missing.append("CIRCLE_API_KEY")
    if not CIRCLE_ENTITY_SECRET:
        missing.append("CIRCLE_ENTITY_SECRET")
    if not CIRCLE_COMPANY_WALLET_ID:
        missing.append("CIRCLE_COMPANY_WALLET_ID")
    if not CIRCLE_PAYOUT_ADDRESS:
        missing.append("CIRCLE_PAYOUT_ADDRESS")
    if not CIRCLE_USDC_TOKEN_ID:
        missing.append("CIRCLE_USDC_TOKEN_ID")
    if missing:
        logger.warning("[%s] settlement skipped — missing env: %s", job_id, ", ".join(missing))
        return None

    logger.info("[%s] initiating USDC transfer: %s USDC", job_id, amount_usdc)

    async with httpx.AsyncClient(timeout=30.0) as client:
        pub_key_pem = await _fetch_entity_public_key(client)
        entity_cipher = _encrypt_entity_secret(pub_key_pem)

        transfer_data = await _create_transfer(client, amount_usdc, entity_cipher)
        tx_id = transfer_data["id"]
        logger.info("[%s] transfer created: tx_id=%s", job_id, tx_id)

        tx = await _poll_transaction(client, tx_id)

    state = tx.get("state", "UNKNOWN")
    tx_hash = tx.get("txHash")
    blockchain = tx.get("blockchain")

    if state != "COMPLETE":
        error_reason = tx.get("errorReason", "unknown")
        logger.error("[%s] settlement failed: state=%s reason=%s", job_id, state, error_reason)
        raise RuntimeError(f"Settlement failed: {state} — {error_reason}")

    logger.info("[%s] settlement complete: tx_hash=%s chain=%s", job_id, tx_hash, blockchain)

    return SettlementResult(
        tx_id=tx_id,
        tx_hash=tx_hash,
        state=state,
        amount_usdc=amount_usdc,
        blockchain=blockchain,
    )
