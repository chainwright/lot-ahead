"""Web Push, standard library + `cryptography` only (r27, seats 02 ADV-02-1 and 13 ADV-13-1 of r26).

A viewer watching inside the Whatnot app never sees this page's buzz. With push she gets one lock-screen ping, one lot
before the piece she asked for, and can stay in Whatnot until then. iPhone: iOS 16.4+ delivers push only to a page
added to the Home Screen; Android Chrome and desktop browsers need nothing extra.

- payload encryption: RFC 8291 (aes128gcm, RFC 8188), one record
- server identity: VAPID, RFC 8292 (ES256 JWT)
- an endpoint is only ever contacted on a known push service over https (the browser hands us the URL, so it is
  untrusted input: no request goes to an arbitrary host)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PUSH_HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com", ".push.apple.com", ".notify.windows.com")


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _pub_bytes(key) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _hmac(key: bytes, msg: bytes) -> bytes:
    return hmac.new(key, msg, hashlib.sha256).digest()


def endpoint_ok(url: str) -> bool:
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    h = (u.hostname or "").lower()
    return u.scheme == "https" and not u.port and any(h == p or (p.startswith(".") and h.endswith(p)) for p in PUSH_HOSTS)


def encrypt(plaintext: bytes, ua_public_b64: str, auth_b64: str, salt: bytes | None = None, as_key=None) -> bytes:
    """RFC 8291 §3.4 / RFC 8188: returns the aes128gcm request body (header + one record)."""
    ua_pub = unb64u(ua_public_b64)
    auth = unb64u(auth_b64)
    if len(ua_pub) != 65 or len(auth) != 16:
        raise ValueError("bad subscription keys")
    salt = salt or os.urandom(16)
    as_key = as_key or ec.generate_private_key(ec.SECP256R1())
    as_pub = _pub_bytes(as_key)
    ecdh = as_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub))
    prk_key = _hmac(auth, ecdh)
    ikm = _hmac(prk_key, b"WebPush: info\x00" + ua_pub + as_pub + b"\x01")
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    ct = AESGCM(cek).encrypt(nonce, plaintext + b"\x02", None)
    return salt + (4096).to_bytes(4, "big") + bytes([len(as_pub)]) + as_pub + ct


class Vapid:
    def __init__(self, key=None, sub: str = "https://example.com/lot-ahead"):
        self.key = key or ec.generate_private_key(ec.SECP256R1())
        self.sub = sub

    @property
    def public_b64(self) -> str:
        return b64u(_pub_bytes(self.key))

    def header(self, endpoint: str, now: float | None = None) -> str:
        u = urllib.parse.urlsplit(endpoint)
        claims = {"aud": f"{u.scheme}://{u.netloc}", "exp": int((now or time.time()) + 12 * 3600), "sub": self.sub}
        si = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode()) + "." + \
             b64u(json.dumps(claims, separators=(",", ":")).encode())
        r, s = decode_dss_signature(self.key.sign(si.encode(), ec.ECDSA(hashes.SHA256())))
        jwt = si + "." + b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
        return f"vapid t={jwt}, k={self.public_b64}"


def valid_subscription(sub) -> bool:
    try:
        k = sub["keys"]
        return endpoint_ok(sub["endpoint"]) and len(unb64u(k["p256dh"])) == 65 and len(unb64u(k["auth"])) == 16
    except (KeyError, TypeError, ValueError):
        return False


def send(vapid: Vapid, sub: dict, payload: dict, ttl: int = 300, opener=urllib.request.urlopen) -> int:
    """POST one push. Returns the HTTP status (201 = accepted; 404/410 = the subscription is gone)."""
    if not valid_subscription(sub):
        return 0
    body = encrypt(json.dumps(payload).encode(), sub["keys"]["p256dh"], sub["keys"]["auth"])
    req = urllib.request.Request(sub["endpoint"], data=body, method="POST", headers={
        "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "TTL": str(ttl),
        "Urgency": "high", "Authorization": vapid.header(sub["endpoint"])})
    try:
        with opener(req, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (urllib.error.URLError, OSError):
        return -1
