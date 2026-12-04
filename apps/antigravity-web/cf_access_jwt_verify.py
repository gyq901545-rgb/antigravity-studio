#!/usr/bin/env python3
"""Cloudflare Access 源站 JWT 强验签模块（fail-closed，与 vps-security-kit 保持一致）。"""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from typing import Any, Iterable

import jwt
from jwt.algorithms import RSAAlgorithm


class CloudflareAccessVerifier:
    def __init__(
        self,
        team_domain: str,
        expected_aud: str,
        allowed_emails: Iterable[str] | None = None,
        allowed_common_names: Iterable[str] | None = None,
        jwks_ttl_sec: int = 3600,
        force_refresh_cooldown_sec: int = 30,
        require_email: bool = True,
    ) -> None:
        self.team_domain = team_domain.strip().rstrip("/")
        if not self.team_domain.startswith("https://"):
            self.team_domain = "https://" + self.team_domain
        self.issuer = self.team_domain
        self.certs_url = f"{self.team_domain}/cdn-cgi/access/certs"
        self.expected_aud = expected_aud.strip()
        self.allowed_emails = {e.strip().lower() for e in (allowed_emails or []) if e.strip()}
        self.allowed_common_names = {c.strip() for c in (allowed_common_names or []) if c.strip()}
        self.jwks_ttl_sec = max(60, int(jwks_ttl_sec))
        self.force_refresh_cooldown_sec = max(5, int(force_refresh_cooldown_sec))
        self.require_email = bool(require_email)
        self._lock = threading.Lock()
        self._keys: dict[str, Any] = {}
        self._fetched_at: float = 0.0
        self._last_force_at: float = 0.0

    def _refresh_jwks(self, force: bool = False) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            if not force and self._keys and (now - self._fetched_at) < self.jwks_ttl_sec:
                return dict(self._keys)
            if force and self._keys and (now - self._last_force_at) < self.force_refresh_cooldown_sec:
                return dict(self._keys)
            if force:
                self._last_force_at = now
            req = urllib.request.Request(
                self.certs_url,
                headers={"User-Agent": "antigravity-web/1.4", "Accept": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            new_keys: dict[str, Any] = {}
            for jwk in data.get("keys") or []:
                kid = jwk.get("kid")
                if kid and jwk.get("kty") == "RSA":
                    new_keys[kid] = RSAAlgorithm.from_jwk(json.dumps(jwk))
            if not new_keys:
                raise ValueError("Empty JWKS returned by Cloudflare Access")
            self._keys = new_keys
            self._fetched_at = now
            return dict(self._keys)

    def verify_token(self, token: str) -> dict[str, Any]:
        token = (token or "").strip()
        if not token:
            raise ValueError("Missing Cf-Access-Jwt-Assertion header")
        hdr = jwt.get_unverified_header(token)
        if hdr.get("alg") != "RS256":
            raise ValueError(f"Unsupported JWT alg: {hdr.get('alg')}")
        kid = hdr.get("kid")
        if not kid:
            raise ValueError("Missing JWT kid")

        keys = self._refresh_jwks(force=False)
        pub = keys.get(kid)
        if pub is None:
            keys = self._refresh_jwks(force=True)
            pub = keys.get(kid)
        if pub is None:
            raise ValueError(f"Unknown JWKS kid: {kid}")

        claims = jwt.decode(
            token,
            key=pub,
            algorithms=["RS256"],
            audience=self.expected_aud,
            issuer=self.issuer,
            options={"require": ["exp", "iat", "iss", "aud"]},
            leeway=30,
        )
        email = str(claims.get("email") or "").strip().lower()
        common_name = str(claims.get("common_name") or "").strip()
        if not email and common_name and self.allowed_common_names and common_name in self.allowed_common_names:
            return claims
        if self.require_email and not email:
            raise ValueError("Missing email claim in Access JWT")
        if self.allowed_emails and email not in self.allowed_emails:
            raise ValueError(f"Email not in allowlist: {email}")
        return claims

    def verify_headers(self, headers: dict[str, str]) -> dict[str, Any]:
        norm = {k.lower(): v for k, v in headers.items()}
        token = norm.get("cf-access-jwt-assertion", "")
        return self.verify_token(token)
