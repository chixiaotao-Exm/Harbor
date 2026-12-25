#!/usr/bin/env python3
"""Seed deterministic, sanitized Harbor data for local UI acceptance.

This script is intended for data-local/ only. It never contacts an upstream
service and uses reserved example domains/IPs and fake token values.
"""

from __future__ import annotations

import argparse
import base64
import json
import sqlite3
import time
from pathlib import Path

PASSWORD_COLUMN = "password"
DEMO_MARKER = "demo_seed_v2"
DEMO_TOTP_SECRET = base64.b32encode(b"harbor-demo-totp-key").decode("ascii").rstrip("=")
EMAIL_PREFIX = "demo."
EMAIL_DOMAIN = "@example.com"


def ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def now() -> int:
    return int(time.time())


def demo_accounts():
    rows = []
    base_ts = now() - 86400 * 45
    countries = ["US", "JP", "DE", "FR", "IN", "AU", "BR", "NL"]
    paid = ["plus", "free", "free", "plus", "free", "free", "pro", "free"]
    promo = ["eligible", "eligible_both", "none", "discount", "team_free", "go_free", "none", "eligible"]

    def add(
        number: int,
        *,
        totp: bool,
        phone: bool,
        deleted: bool = False,
        plan: str = "free",
        promo_state: str = "none",
        country: str = "US",
        mfa_state: str = "ok",
    ):
        email = f"{EMAIL_PREFIX}{number:02d}{EMAIL_DOMAIN}"
        created = base_ts + number * 86400
        phone_value = f"+1 202 555 {1000 + number:04d}" if phone else ""
        session_at = now() - number * 1800 if totp and not deleted else 0
        session_json = '{"demo":true,"account":"' + email + '"}' if session_at else ""
        rows.append(
            {
                "email": email,
                PASSWORD_COLUMN: f"DemoOnlyPass-{number:02d}!",
                # Valid but deliberately unusable demo-only Base32 secret.
                "totp_secret": DEMO_TOTP_SECRET if totp else "",
                "name": f"Demo User {number:02d}",
                "birthdate": "1995-01-15",
                "token": f"demo-access-token-{number:02d}" if session_at else "",
                "proxy": "",
                "ip": f"198.51.100.{number}",
                f"has_{PASSWORD_COLUMN}": 1,
                "mfa_state": mfa_state,
                "attempts": 0,
                "error": "demo failed state" if mfa_state == "fail" else "",
                "price_country": country,
                "price_currency": "USD",
                "price_plus": 20.0 if plan in {"plus", "pro"} else 0.0,
                "price_pro": 200.0 if plan == "pro" else 0.0,
                "price_at": now() - number * 600 if plan == "free" else 0,
                "promo_state": promo_state,
                "promo_label": {
                    "eligible": "Plus 首月免费",
                    "eligible_both": "Plus+Team 免费",
                    "team_free": "Team 首月免费",
                    "go_free": "Go 免费",
                    "discount": "Plus 折扣",
                    "none": "无优惠",
                }.get(promo_state, ""),
                "plan_type": plan,
                "session_json": session_json,
                "session_at": session_at,
                "session_checked_at": session_at,
                "phone": phone_value,
                "phone_country": "US" if phone else "",
                "phone_state": "ok" if phone else "",
                "deleted": 1 if deleted else 0,
                "created_at": created,
                "updated_at": now(),
            }
        )

    # Normal accounts: complete credentials, 2FA and phone.
    for i in range(1, 13):
        add(
            i,
            totp=True,
            phone=True,
            plan=paid[(i - 1) % len(paid)],
            promo_state=promo[(i - 1) % len(promo)],
            country=countries[(i - 1) % len(countries)],
        )
    # Accounts intentionally placed in each incomplete tab.
    for i in range(13, 17):
        add(i, totp=False, phone=True, country=countries[(i - 1) % len(countries)], mfa_state="queued")
    for i in range(17, 20):
        add(i, totp=True, phone=False, country=countries[(i - 1) % len(countries)])
    for i in range(20, 22):
        add(i, totp=False, phone=False, country=countries[(i - 1) % len(countries)], mfa_state="none")
    for i in range(22, 24):
        add(i, totp=True, phone=True, deleted=True, country=countries[(i - 1) % len(countries)], mfa_state="fail")
    return rows


def seed_phone_stats(db: sqlite3.Connection):
    countries = [
        ("16", "美国", 18, 2),
        ("31", "日本", 12, 3),
        ("25", "德国", 9, 1),
        ("132", "法国", 6, 2),
    ]
    for cid, name, ok, fail in countries:
        db.execute(
            """INSERT OR REPLACE INTO phone_country_stats
               (country_id, country_name, ok_count, fail_count, updated_at)
               VALUES (?, ?, ?, ?, ?)""",
            (cid, name, ok, fail, now()),
        )
        providers = [("sms-01", 0.035, 12, 2), ("sms-02", 0.055, 8, 1)]
        for pid, price, stock, p_fail in providers:
            db.execute(
                """INSERT OR REPLACE INTO phone_provider_stats
                   (country_id, provider_id, ok_count, fail_count,
                    consecutive_fails, cooldown_until, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (cid, pid, max(0, ok // 2), p_fail, 0, 0, now()),
            )


def seed_runs(db: sqlite3.Connection):
    started = now() - 3600
    cur = db.execute(
        "INSERT INTO runs(started_at, ended_at, total, ok, fail) VALUES (?, ?, ?, ?, ?)",
        (started, now() - 300, 24, 21, 3),
    )
    run_id = cur.lastrowid
    for i, state in enumerate(["ok"] * 7 + ["fail", "running", "ok"]):
        db.execute(
            "INSERT INTO run_items(run_id, email, stage, state, note, at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                run_id,
                f"{EMAIL_PREFIX}{i + 1:02d}{EMAIL_DOMAIN}",
                ["OAuth 授权", "密码写入", "2FA 校验", "会话保存"][i % 4],
                state,
                "demo data" if state != "fail" else "demo retry required",
                now() - (10 - i) * 60,
            ),
        )


def seed_oauth(db: sqlite3.Connection, account_ids: list[int]):
    # OAuth sidecar creates these tables on startup. Keep values fake and clearly
    # unusable so the UI can render authorized/un-authorized states safely.
    for idx, account_id in enumerate(account_ids[:7], start=1):
        email = f"{EMAIL_PREFIX}{account_id:02d}{EMAIL_DOMAIN}"
        target = "sub2api" if idx % 3 else "cpa"
        db.execute(
            """INSERT OR REPLACE INTO oauth_tokens
               (account_id, email, target, access_token, refresh_token, id_token,
                chatgpt_account_id, chatgpt_user_id, organization_id, plan_type,
                expires_at, last_refresh, auth_url, proxy_url,
                upstream_models_json, fingerprint_seed, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                account_id,
                email,
                target,
                f"demo-access-{account_id:02d}",
                f"demo-refresh-{account_id:02d}",
                f"demo-id-{account_id:02d}",
                f"demo-chatgpt-account-{account_id:02d}",
                f"demo-user-{account_id:02d}",
                f"demo-org-{account_id:02d}",
                "plus" if idx % 4 == 0 else "free",
                "2099-01-01T00:00:00Z",
                "2099-01-01T00:00:00Z",
                "https://example.com/demo-oauth",
                "",
                "",
                f"demo-fingerprint-{account_id:02d}",
                now(),
            ),
        )


def reset_demo(db: sqlite3.Connection):
    rows = db.execute(
        f"SELECT id FROM accounts WHERE email LIKE ?", (f"{EMAIL_PREFIX}%{EMAIL_DOMAIN}",)
    ).fetchall()
    ids = [int(row[0]) for row in rows]
    if ids:
        marks = ",".join("?" for _ in ids)
        db.execute(f"DELETE FROM oauth_tokens WHERE account_id IN ({marks})", ids)
        db.execute(f"DELETE FROM mfa_events WHERE account_id IN ({marks})", ids)
        db.execute(f"DELETE FROM accounts WHERE id IN ({marks})", ids)
    db.execute("DELETE FROM phone_provider_stats")
    db.execute("DELETE FROM phone_country_stats")
    db.execute("DELETE FROM run_items WHERE note LIKE 'demo%'")
    db.execute("DELETE FROM runs WHERE total = 24 AND ok = 21 AND fail = 3")
    db.execute("DELETE FROM meta WHERE key = ?", (DEMO_MARKER,))


def seed(db_path: Path, reset: bool):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(db_path), timeout=30)
    db.execute("PRAGMA busy_timeout=30000")
    try:
        db.execute("BEGIN IMMEDIATE")
        if reset:
            reset_demo(db)
        marker = db.execute("SELECT val FROM meta WHERE key = ?", (DEMO_MARKER,)).fetchone()
        if marker:
            db.commit()
            print(f"demo data already seeded: {marker[0]}")
            return

        accounts = demo_accounts()
        columns = list(accounts[0].keys())
        quoted = ", ".join(ident(c) for c in columns)
        placeholders = ", ".join("?" for _ in columns)
        insert = f"INSERT OR IGNORE INTO accounts ({quoted}) VALUES ({placeholders})"
        ids = []
        for row in accounts:
            values = [row[c] for c in columns]
            db.execute(insert, values)
            account_id = db.execute("SELECT id FROM accounts WHERE email = ?", (row["email"],)).fetchone()[0]
            ids.append(int(account_id))

        seed_phone_stats(db)
        seed_runs(db)
        seed_oauth(db, ids)
        db.execute(
            "INSERT OR REPLACE INTO meta(key, val) VALUES (?, ?)",
            (DEMO_MARKER, f"seeded_at={now()};accounts={len(ids)}"),
        )
        db.commit()
        print(f"seeded sanitized demo data: accounts={len(ids)}, oauth=7, phone_countries=4, runs=1")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed sanitized Harbor local demo data")
    parser.add_argument("--db", required=True, help="Harbor SQLite database path")
    parser.add_argument("--reset", action="store_true", help="Remove the demo rows and marker")
    args = parser.parse_args()
    db_path = Path(args.db).expanduser().resolve()
    if "data-local" not in db_path.parts:
        raise SystemExit("refusing to seed a database outside a data-local directory")
    seed(db_path, args.reset)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
