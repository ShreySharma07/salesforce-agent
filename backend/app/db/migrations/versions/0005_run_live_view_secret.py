"""encrypt the live-view VNC password: runs.live_view_secret

Revision ID: 0005_run_live_view_secret
Revises: 0004_auth
Create Date: 2026-12-09

The VNC password used to be embedded in runs.live_view_url (and the JSON
payload) in plaintext. This adds `live_view_secret` for the Fernet-encrypted
password and scrubs `password=...` from every existing row. Old runs are not
live any more, so their passwords are dropped rather than migrated.
"""
from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import sqlalchemy as sa
from alembic import op

revision = "0005_run_live_view_secret"
down_revision = "0004_auth"
branch_labels = None
depends_on = None


def _strip_password(url: str | None) -> str | None:
    if not url or "password" not in url:
        return url
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if k.lower() != "password"]
    return urlunsplit(parts._replace(query=urlencode(query)))


def upgrade() -> None:
    op.add_column("runs", sa.Column("live_view_secret", sa.LargeBinary(), nullable=True))

    conn = op.get_bind()
    rows = conn.execute(sa.text(
        "SELECT id, live_view_url, payload FROM runs WHERE live_view_url LIKE '%password%'"
    )).fetchall()
    for run_id, url, payload in rows:
        data = payload if isinstance(payload, dict) else json.loads(payload or "{}")
        data["live_view_url"] = _strip_password(data.get("live_view_url"))
        conn.execute(
            sa.text("UPDATE runs SET live_view_url = :u, payload = :p WHERE id = :i")
            .bindparams(sa.bindparam("p", type_=sa.JSON())),
            {"u": _strip_password(url), "p": data, "i": run_id},
        )


def downgrade() -> None:
    op.drop_column("runs", "live_view_secret")
