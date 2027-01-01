"""Polymarket US Retail API client (signed REST) for polymarket_imm.py.

Docs: https://docs.polymarket.us (api-reference). Two hosts:
  api.polymarket.us      signed: orders, portfolio, account, incentives -- and
                         it serves market details + books too
  gateway.polymarket.us  public: markets, books, events
Reads go to the signed host whenever we have a key. Measured 2026-10-04:
Cloudflare 429s the gateway after ~5 requests even at 2/s (HTML page,
Retry-After 10), while the signed host took 15/s with no 429s.

Auth (Retail keys): Ed25519 over f"{ts_ms}{METHOD}{path}" -- the bare path, no
query string, no body -- sent as X-PM-Access-Key / X-PM-Timestamp /
X-PM-Signature. The secret is base64 of the 64-byte key (seed + public key);
the first 32 bytes are the seed.

Credentials: POLYMARKET_US_KEY_ID + POLYMARKET_US_SECRET_KEY, else the JSON file
at POLYMARKET_US_CREDENTIALS (default ~/.polymarket_us/credentials.json, keys
"key_id" / "secret_key"). Never put them in this repo: it is public.

Reads retry on 429/5xx; writes never retry (a retried create could double an
order -- Retail has no client order id to dedupe on).
"""
from __future__ import annotations

import base64
import json
import os
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import requests
from cryptography.hazmat.primitives.asymmetric import ed25519

API_BASE = "https://api.polymarket.us"
GATEWAY_BASE = "https://gateway.polymarket.us"
DEFAULT_CRED_PATH = os.path.join(os.path.expanduser("~"), ".polymarket_us",
                                 "credentials.json")

# The docs disagree (25/s per IP vs 20/s per key), and Cloudflare counts per IP:
# two bots on one machine share it (live 10/4: the paper test's first scan
# overlapped the live bot's rescan and 429'd a live order). POLYMARKET_US_MAX_RPS
# sets this process's share.
MIN_REQUEST_GAP_S = 1.0 / float(os.environ.get("POLYMARKET_US_MAX_RPS") or 15.0)
CREATE_BATCH = 20                 # orders in one POST /v1/orders/batched
INCENTIVES_PAGE_GAP_S = 0.22      # /v1/incentives: 5 requests/s
INCENTIVES_SYMBOLS = 200          # markets asked for by name in one request
READ_RETRY_DELAYS_S = (1.0, 3.0)


class PolymarketUSError(Exception):
    """Non-2xx response. .status is the HTTP code (0 = transport failure)."""

    def __init__(self, status: int, body: str, method: str, path: str):
        self.status = status
        self.body = body
        self.method = method
        self.path = path
        super().__init__(f"{method} {path} -> {status}: {body[:300]}")


def load_credentials() -> Tuple[str, str]:
    key_id = os.environ.get("POLYMARKET_US_KEY_ID", "").strip()
    secret = os.environ.get("POLYMARKET_US_SECRET_KEY", "").strip()
    if key_id and secret:
        return key_id, secret
    path = os.environ.get("POLYMARKET_US_CREDENTIALS", DEFAULT_CRED_PATH)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        raise RuntimeError(
            f"no Polymarket US credentials: set POLYMARKET_US_KEY_ID and "
            f"POLYMARKET_US_SECRET_KEY, or write {path}") from None
    return str(data["key_id"]).strip(), str(data["secret_key"]).strip()


def _private_key(secret_b64: str) -> ed25519.Ed25519PrivateKey:
    raw = base64.b64decode(secret_b64)
    if len(raw) not in (32, 64):
        raise ValueError(f"secret decodes to {len(raw)} bytes; expected 32 or 64")
    return ed25519.Ed25519PrivateKey.from_private_bytes(raw[:32])


class PolymarketUSClient:
    def __init__(self, key_id: Optional[str] = None, secret_key: Optional[str] = None,
                 timeout: float = 10.0, signed: bool = True):
        self.timeout = timeout
        self._session = requests.Session()
        self._lock = threading.Lock()
        self._last_request = 0.0
        self._blocked_until = 0.0
        self._key_id = None
        self._pk = None
        if signed:
            if not (key_id and secret_key):
                key_id, secret_key = load_credentials()
            self._key_id = key_id
            self._pk = _private_key(secret_key)

    # ------------------------------------------------------------------ core

    def sign_headers(self, method: str, path: str,
                     ts_ms: Optional[int] = None) -> Dict[str, str]:
        if self._pk is None:
            raise RuntimeError("client was built unsigned")
        ts = str(ts_ms if ts_ms is not None else int(time.time() * 1000))
        sig = self._pk.sign(f"{ts}{method.upper()}{path}".encode("utf-8"))
        return {"X-PM-Access-Key": self._key_id, "X-PM-Timestamp": ts,
                "X-PM-Signature": base64.b64encode(sig).decode("ascii"),
                "Content-Type": "application/json"}

    def _pace(self) -> None:
        """One request per MIN_REQUEST_GAP_S across all threads, and nobody goes
        while a 429's Retry-After is running."""
        with self._lock:
            now = time.monotonic()
            wait = max(self._last_request + MIN_REQUEST_GAP_S, self._blocked_until) - now
            if wait > 0:
                time.sleep(wait)
            self._last_request = time.monotonic()

    def _back_off(self, resp: requests.Response) -> None:
        try:
            secs = float(resp.headers.get("Retry-After") or 1.0)
        except ValueError:
            secs = 1.0
        with self._lock:
            self._blocked_until = max(self._blocked_until,
                                      time.monotonic() + min(max(secs, 0.5), 15.0))

    def _request(self, method: str, base: str, path: str,
                 params: Optional[Dict[str, Any]] = None,
                 body: Optional[Dict[str, Any]] = None,
                 signed: bool = True, idempotent: bool = False) -> Any:
        is_read = method == "GET" or idempotent     # cancels are safe to repeat
        attempts = (0.0,) + (READ_RETRY_DELAYS_S if is_read else ())
        last_err: Optional[PolymarketUSError] = None
        for delay in attempts:
            if delay:
                time.sleep(delay)
            self._pace()
            headers = self.sign_headers(method, path) if signed else {}
            try:
                resp = self._session.request(
                    method, base + path, params=params,
                    data=json.dumps(body) if body is not None else None,
                    headers=headers, timeout=self.timeout)
            except requests.RequestException as e:
                last_err = PolymarketUSError(0, repr(e), method, path)
                if is_read:
                    continue
                raise last_err
            if resp.status_code < 300:
                return resp.json() if resp.content else {}
            last_err = PolymarketUSError(resp.status_code, resp.text, method, path)
            if resp.status_code == 429:
                self._back_off(resp)
            if not (is_read and (resp.status_code == 429 or resp.status_code >= 500)):
                break
        raise last_err

    def _get(self, path, params=None, public=False):
        """public=True marks market data, which either host serves: signed host
        when we have a key (see module doc), the gateway otherwise."""
        if public and self._pk is None:
            return self._request("GET", GATEWAY_BASE, path, params=params, signed=False)
        return self._request("GET", API_BASE, path, params=params)

    def _post(self, path, body, idempotent=False):
        return self._request("POST", API_BASE, path, body=body, idempotent=idempotent)

    # --------------------------------------------------------------- public

    def markets(self, **params) -> List[dict]:
        return self._get("/v1/markets", params=params, public=True).get("markets", [])

    def market(self, slug: str) -> dict:
        return self._get(f"/v1/market/slug/{slug}", public=True).get("market", {})

    def book(self, slug: str) -> dict:
        """{marketSlug, bids:[{px:{value}, qty}], offers:[...], state, stats}.
        One YES book: bids best (highest) first, offers best (lowest) first."""
        return self._get(f"/v1/markets/{slug}/book", public=True).get("marketData", {})

    # --------------------------------------------------------------- signed

    def balances(self) -> List[dict]:
        return self._get("/v1/account/balances").get("balances", [])

    def positions(self) -> Dict[str, dict]:
        """slug -> position (use the *Decimal fields), all pages."""
        out: Dict[str, dict] = {}
        cursor = None
        for _ in range(100):
            params = {"limit": 100}
            if cursor:
                params["cursor"] = cursor
            data = self._get("/v1/portfolio/positions", params=params)
            out.update(data.get("positions") or {})
            cursor = data.get("nextCursor")
            if data.get("eof") or not cursor:
                break
        return out

    def trades(self, limit: int = 100, cursor: Optional[str] = None,
               market_slug: Optional[str] = None) -> dict:
        params = {"types": "ACTIVITY_TYPE_TRADE", "limit": limit,
                  "sortOrder": "SORT_ORDER_DESCENDING"}
        if cursor:
            params["cursor"] = cursor
        if market_slug:
            params["marketSlug"] = market_slug
        return self._get("/v1/portfolio/activities", params=params)

    BALANCE_CHANGE_TYPES = ("ACTIVITY_TYPE_ACCOUNT_DEPOSIT", "ACTIVITY_TYPE_ACCOUNT_ADVANCED_DEPOSIT",
                            "ACTIVITY_TYPE_ACCOUNT_WITHDRAWAL", "ACTIVITY_TYPE_REFERRAL_BONUS")

    def balance_changes(self, limit: int = 50) -> List[dict]:
        """Newest deposits / withdrawals / bonuses (activities with an
        accountBalanceChange{status, amount, createTime})."""
        data = self._get("/v1/portfolio/activities",
                         params={"types": list(self.BALANCE_CHANGE_TYPES), "limit": limit,
                                 "sortOrder": "SORT_ORDER_DESCENDING"})
        return data.get("activities") or []

    def incentives(self, statuses: Iterable[str] = ("active",),
                   program_type: str = "liquidityProgram",
                   keep: Optional[Callable[[dict], Any]] = None,
                   symbols: Optional[List[str]] = None) -> List[dict]:
        """All pages of /v1/incentives (500 per page is the server's max), or
        only the rows `keep` wants (all of them at once is 100+ MB), or only
        those of the markets in `symbols` (200 a request: about a second).
        Query params MUST be snake_case -- camelCase ones are silently ignored.
        The endpoint allows 5 requests/s, so pages are spaced out."""
        out: List[dict] = []
        if symbols is not None:
            for i in range(0, len(symbols), INCENTIVES_SYMBOLS):
                if i:
                    time.sleep(INCENTIVES_PAGE_GAP_S)
                data = self._get("/v1/incentives", params={
                    "statuses": list(statuses), "program_type": program_type, "page_size": 500,
                    "symbols": symbols[i:i + INCENTIVES_SYMBOLS]})
                out.extend(data.get("programs") or [])
            return out
        token = None
        for page in range(400):
            if page:
                time.sleep(INCENTIVES_PAGE_GAP_S)
            params: Dict[str, Any] = {"statuses": list(statuses),
                                      "program_type": program_type, "page_size": 500}
            if token:
                params["page_token"] = token
            data = self._get("/v1/incentives", params=params)
            out.extend(p for p in data.get("programs") or [] if keep is None or keep(p))
            token = data.get("nextPageToken")
            if not token:
                break
        return out

    def incentive_earnings(self, start_date: str, end_date: str,
                           market_slug: Optional[str] = None) -> List[dict]:
        params = {"start_date": start_date, "end_date": end_date}
        if market_slug:
            params["market_slug"] = market_slug
        return self._get("/v1/incentives/earnings", params=params).get("rewards", [])

    def open_orders(self, slugs: Optional[Iterable[str]] = None) -> List[dict]:
        params = {"slugs": list(slugs)} if slugs else None
        return self._get("/v1/orders/open", params=params).get("orders", [])

    def order(self, order_id: str) -> dict:
        """One order of ours in any state, open or done."""
        return self._get(f"/v1/order/{order_id}").get("order") or {}

    def create_order(self, body: Dict[str, Any]) -> dict:
        """POST /v1/orders -> {id, executions}. A 200 is not acceptance: the
        order can still be rejected afterwards (confirm via open orders)."""
        return self._post("/v1/orders", body)

    def create_orders(self, bodies: List[Dict[str, Any]]) -> List[str]:
        """POST /v1/orders/batched, at most CREATE_BATCH bodies of `create_order` -> their ids in
        the order sent. One request: a body the gateway refuses fails them all (400). What the
        exchange then does with each comes on the order stream, not here; like a 200 of
        `create_order`, an id is not acceptance."""
        if not 0 < len(bodies) <= CREATE_BATCH:
            raise ValueError(f"create_orders takes 1 to {CREATE_BATCH} orders")
        return list(self._post("/v1/orders/batched", {"orders": bodies}).get("createdOrderIds") or [])

    def preview_order(self, body: Dict[str, Any]) -> dict:
        """POST /v1/order/preview: validates a create body and returns the Order
        it would be, WITHOUT inserting it ("Creates an order preview without
        inserting it")."""
        return self._post("/v1/order/preview", {"request": body})

    def cancel_order(self, order_id: str, slug: str) -> dict:
        return self._post(f"/v1/order/{order_id}/cancel", {"marketSlug": slug}, idempotent=True)

    def cancel_orders(self, pairs: List[Tuple[str, str]]) -> List[str]:
        """Batch cancel [(order_id, slug)], 20 per call. Unknown ids are
        silently ignored by the exchange, so the echo proves nothing."""
        done: List[str] = []
        for i in range(0, len(pairs), 20):
            chunk = [{"orderId": oid, "marketSlug": slug} for oid, slug in pairs[i:i + 20]]
            data = self._post("/v1/orders/batched/cancel", {"orders": chunk}, idempotent=True)
            done.extend(data.get("canceledOrderIds") or [])
        return done

    def cancel_all(self, slugs: Iterable[str]) -> List[str]:
        """Cancel every open order in these markets. Refuses an empty list:
        the exchange reads [] as ALL markets, which would also cancel orders
        placed by hand in the app."""
        slugs = list(slugs)
        if not slugs:
            raise ValueError("cancel_all needs explicit slugs")
        data = self._post("/v1/orders/open/cancel", {"slugs": slugs}, idempotent=True)
        return data.get("canceledOrderIds") or []
