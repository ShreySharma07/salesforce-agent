"""
Live-view (noVNC) password handling.

The live view is a browser logged into the user's Salesforce, so its VNC
password is a real secret. It is never persisted in plaintext:

  - `Run.live_view_url` (column and JSON payload) holds the URL WITHOUT it.
  - The password is Fernet-encrypted with the vault key and stored in the
    separate `runs.live_view_secret` column, which is not part of the Run
    payload and never serialized by the API.
  - Only the owner's GET /runs/{id} re-attaches it, and only while the run
    is PROVISIONING/RUNNING. When the run ends the ciphertext is wiped.
"""
from __future__ import annotations

import logging
from urllib.parse import urlencode

from app.schemas.run import Run, RunStatus
from app.services.run_repo import get_repository
from app.services.vault import VaultError, decrypt_payload, encrypt_payload

log = logging.getLogger(__name__)

LIVE_STATUSES = frozenset({RunStatus.PROVISIONING, RunStatus.RUNNING})


async def store_password(run_id: str, password: str | None) -> None:
    """Encrypt and store a run's VNC password. A vault misconfiguration is
    logged and the password dropped: the run still works, only autoconnect
    to the live view does not."""
    if not password:
        return
    try:
        ciphertext = encrypt_payload({"vnc_password": password})
    except VaultError as e:
        log.warning("live view: cannot encrypt VNC password for run %s: %s", run_id, e)
        return
    await get_repository().set_live_view_secret(run_id, ciphertext)


async def clear_password(run_id: str) -> None:
    """Wipe the stored secret once the sandbox is gone. Never raises."""
    try:
        await get_repository().set_live_view_secret(run_id, None)
    except Exception as e:
        log.warning("live view: could not clear secret for run %s: %s", run_id, e)


async def with_password(run: Run) -> Run:
    """Return a copy of an owner-scoped Run whose live_view_url carries the
    password, if the run is live and a secret exists. Otherwise the run as-is.
    The returned copy must never be saved."""
    if run.status not in LIVE_STATUSES or not run.live_view_url:
        return run
    ciphertext = await get_repository().get_live_view_secret(run.id)
    if not ciphertext:
        return run
    try:
        password = decrypt_payload(ciphertext).get("vnc_password")
    except VaultError as e:
        log.warning("live view: cannot decrypt VNC password for run %s: %s", run.id, e)
        return run
    if not password:
        return run
    sep = "&" if "?" in run.live_view_url else "?"
    url = f"{run.live_view_url}{sep}{urlencode({'password': password})}"
    return run.model_copy(update={"live_view_url": url})
