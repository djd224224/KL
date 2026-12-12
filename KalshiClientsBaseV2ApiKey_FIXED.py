import requests
import json
from datetime import datetime as dt
from urllib3.exceptions import HTTPError
from dateutil import parser
from typing import Any, Dict, List, Optional, Tuple
from datetime import datetime
from datetime import timedelta

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa, ed25519
from cryptography.exceptions import InvalidSignature
import time 
import base64
import os

try:
    # which key id goes with a key, and Ed25519 signing (the 2026-12-07 key
    # rotation, Jack: "rotate Kalshi API key ... make sure clean handover")
    import kalshi_key as _kalshi_key
except Exception:  # noqa: BLE001
    _kalshi_key = None


# Connect/read timeouts for every HTTP call. Without these, requests can hang
# forever on a dead connection and stall a bot's whole loop with quotes resting.
HTTP_TIMEOUT_SECONDS = (
    float(os.environ.get("KALSHI_HTTP_CONNECT_TIMEOUT", 5)),
    float(os.environ.get("KALSHI_HTTP_READ_TIMEOUT", 20)),
)

# Retry policy for GETs only. Reads (orders/positions/markets/fills) are
# idempotent, so reissuing one is always safe — while a single transient
# connection reset surfacing to the caller can kill an entire scheduled
# trading run. POST/DELETE stay single-shot in this client: a dropped
# response leaves it unknown whether the order/cancel actually landed, and
# blind resends could double-place.
GET_RETRY_ATTEMPTS = max(1, int(os.environ.get("KALSHI_GET_RETRY_ATTEMPTS", "3")))
GET_RETRY_BACKOFF_SECONDS = (1.0, 3.0)   # sleep before 2nd, 3rd attempt
GET_RETRYABLE_STATUSES = (429, 502, 503, 504)

# Per-process min gap between API calls (self-imposed throttle, distinct from
# the account-wide token bucket). Default 100ms = 10 calls/s. Set
# KALSHI_RATE_LIMIT_MS lower for a single bot that needs more throughput once
# the account tier allows it (IMM on Advanced: 300/s write budget) — env-
# scoped so the shared crypto fleet keeps the conservative default.
RATE_LIMIT_MS = max(0.0, float(os.environ.get("KALSHI_RATE_LIMIT_MS", "100")))


# Every 429 (Too Many Requests) a client in this process received (2026-10-17,
# incentive_mm's rate-limit alert reads it): "writes" = POST / DELETE / PUT,
# each a rejected order write; "reads" = GET, which get() retries.
RATE_LIMITED = {"writes": 0, "reads": 0, "last_ts": 0.0, "last": ""}


def _note_rate_limited(response) -> None:
    try:
        req = response.request
        method = str(getattr(req, "method", "") or "").upper()
        RATE_LIMITED["reads" if method == "GET" else "writes"] += 1
        RATE_LIMITED["last_ts"] = time.time()
        RATE_LIMITED["last"] = f"{method} {str(getattr(req, 'path_url', '') or '').split('?')[0]}"
    except Exception:
        pass


class KalshiClient:
    """A simple client that allows utils to call authenticated Kalshi API endpoints."""
    def __init__(
        self,
        host: str,
        key_id: str,
        private_key: rsa.RSAPrivateKey,
        user_id: Optional[str] = None,
    ):
        """Initializes the client and logs in the specified user.
        Raises an HttpError if the user could not be authenticated.
        """

        self.host = host
        self.key_id: key_id
        self.private_key: private_key
        self.user_id = user_id
        self.last_api_call = datetime.now()
        # Per-client network bounds: the module defaults, so every bot is
        # unchanged unless it sets its own (incentive_mm.bound_trading_client,
        # 2026-10-09: a hang watchdog to feed).
        self.http_timeout = HTTP_TIMEOUT_SECONDS
        self.get_attempts = GET_RETRY_ATTEMPTS
        # Opt-in HTTP keep-alive (KALSHI_HTTP_KEEPALIVE=1): reuse one pooled
        # TLS connection instead of paying a fresh ~1s handshake on EVERY call
        # (measured 2026-07-19: ~1070ms/call cold vs ~30ms pooled). Default OFF
        # so existing bots are untouched until each opts in. Session-level
        # retries are CONNECT-ONLY: a connect failure means the request never
        # reached Kalshi, so a retry cannot double-place an order. (Transient
        # failures on GETs are additionally retried in get() itself, session
        # or not; POST/DELETE errors surface to the caller unchanged.)
        self._session = None
        if os.environ.get("KALSHI_HTTP_KEEPALIVE", "0") == "1":
            try:
                from requests.adapters import HTTPAdapter
                from urllib3.util.retry import Retry
                self._session = requests.Session()
                self._session.mount("https://", HTTPAdapter(max_retries=Retry(
                    connect=2, read=0, redirect=0, status=0, other=0)))
            except Exception:
                self._session = None   # fall back to per-call connections

    def _http(self):
        return self._session if self._session is not None else requests

    """Built in rate-limiter. We STRONGLY encourage you to keep 
    some sort of rate limiting, just in case there is a bug in your 
    code. Feel free to adjust the threshold"""
    def rate_limit(self) -> None:
        # Min gap between API calls (env-tunable, see RATE_LIMIT_MS).
        threshold_ms = RATE_LIMIT_MS
        if threshold_ms <= 0:
            self.last_api_call = datetime.now()
            return
        now = datetime.now()
        threshold_in_microseconds = 1000 * threshold_ms
        threshold_in_seconds = threshold_ms / 1000
        if now - self.last_api_call < timedelta(microseconds=threshold_in_microseconds):
            time.sleep(threshold_in_seconds)
        self.last_api_call = datetime.now()

    def post(self, path: str, body: dict) -> Any:
        """POSTs to an authenticated Kalshi HTTP endpoint.
        Returns the response body. Raises an HttpError on non-2XX results.
        """
        self.rate_limit()

        response = self._http().post(
            self.host + path, data=body, headers=self.request_headers("POST", path),
            timeout=self.http_timeout,
        )
        self.raise_if_bad_response(response)
        return response.json()

    def get(self, path: str, params: Dict[str, Any] = {}) -> Any:
        """GETs from an authenticated Kalshi HTTP endpoint.
        Returns the response body. Raises an HttpError on non-2XX results.
        Transient failures (connection reset/timeout, 429/5xx) are retried up
        to self.get_attempts (GET_RETRY_ATTEMPTS) times — safe because GETs
        are idempotent."""
        last_error = None
        for attempt in range(self.get_attempts):
            if attempt:
                time.sleep(GET_RETRY_BACKOFF_SECONDS[
                    min(attempt - 1, len(GET_RETRY_BACKOFF_SECONDS) - 1)])
            self.rate_limit()
            try:
                # Headers rebuilt on every attempt: the auth signature embeds
                # a timestamp Kalshi rejects once it drifts stale.
                response = self._http().get(
                    self.host + path, headers=self.request_headers("GET", path), params=params,
                    timeout=self.http_timeout,
                )
                self.raise_if_bad_response(response)
                return response.json()
            except (requests.exceptions.ConnectionError,
                    requests.exceptions.Timeout,
                    requests.exceptions.ChunkedEncodingError) as err:
                last_error = err
            except HttpError as err:
                if err.status not in GET_RETRYABLE_STATUSES:
                    raise
                last_error = err
        raise last_error

    def delete(self, path: str, params: Dict[str, Any] = {}) -> Any:
        """Posts from an authenticated Kalshi HTTP endpoint.
        Returns the response body. Raises an HttpError on non-2XX results."""
        self.rate_limit()

        response = self._http().delete(
            self.host + path, headers=self.request_headers("DELETE", path), params=params,
            timeout=self.http_timeout,
        )
        self.raise_if_bad_response(response)
        return response.json()

    def request_headers(self, method: str, path: str) -> Dict[str, Any]:
        # Get the current time
        current_time = datetime.now()

        # Convert the time to a timestamp (seconds since the epoch)
        timestamp = current_time.timestamp()

        # Convert the timestamp to milliseconds
        current_time_milliseconds = int(timestamp * 1000)
        timestampt_str = str(current_time_milliseconds)

        # remove query params
        path_parts = path.split('?')
        

        msg_string = timestampt_str + method + '/trade-api/v2' + path_parts[0]
        signature = self.sign_pss_text(msg_string)

        headers = {"Content-Type": "application/json"}

        headers["KALSHI-ACCESS-KEY"] = self.key_id
        headers["KALSHI-ACCESS-SIGNATURE"] = signature
        headers["KALSHI-ACCESS-TIMESTAMP"] = timestampt_str
        return headers
    
    def sign_pss_text(self, text: str) -> str:
        # Before signing, we need to hash our message.
        # The hash is what we actually sign.
        # Convert the text to bytes
        message = text.encode('utf-8')
        # ED25519 KEYS (2026-12-07, Jack's second account for the IMM mirror:
        # Kalshi's account settings now make Ed25519 keys by default). They sign
        # the same pre-sign text directly -- RFC 8032, no pre-hash, no padding --
        # and the signature goes out base64-encoded in the same header:
        # "Headers, pre-sign text, permissions and errors are identical for both
        # types. Kalshi selects the verification algorithm from the registered
        # public key" (docs.kalshi.com/getting_started/api_keys). The key's
        # parsed type decides, never its PEM header: a PKCS#8 RSA key has the
        # same "BEGIN PRIVATE KEY" header. Every RSA key signs exactly as before.
        # The name stays sign_pss_text: every caller signs through it (the REST
        # headers below and the bots' websocket handshakes).
        if isinstance(self.private_key, ed25519.Ed25519PrivateKey):
            return base64.b64encode(self.private_key.sign(message)).decode('utf-8')
        try:
            signature = self.private_key.sign(
                message,
                padding.PSS(
                    mgf=padding.MGF1(hashes.SHA256()),
                    salt_length=padding.PSS.DIGEST_LENGTH
                ),
                hashes.SHA256()
            )
            return base64.b64encode(signature).decode('utf-8')
        except InvalidSignature as e:
            raise ValueError("RSA sign PSS failed") from e

    def raise_if_bad_response(self, response: requests.Response) -> None:
        if response.status_code == 429:
            _note_rate_limited(response)
        if response.status_code not in range(200, 299):
            err = HttpError(response.reason, response.status_code)
            try:
                err.body = response.text[:500]
            except Exception:
                err.body = ""
            raise err
    
    def query_generation(self, params:dict) -> str:
        # 'self' sneaks in when callers pass locals(); it must not become a
        # query param (harmless to Kalshi, but garbage in the URL).
        relevant_params = {k:v for k,v in params.items() if v != None and k != 'self'}
        if len(relevant_params):
            query = '?'+''.join("&"+str(k)+"="+str(v) for k,v in relevant_params.items())[1:]
        else:
            query = ''
        return query

class HttpError(Exception):
    """Represents an HTTP error with reason and status code."""
    def __init__(self, reason: str, status: int):
        super().__init__(reason)
        self.reason = reason
        self.status = status

    def __str__(self) -> str:
        return "HttpError(%d %s)" % (self.status, self.reason)

class ExchangeClient(KalshiClient):
    def __init__(self, 
                    exchange_api_base: str,
                    key_id: str, 
                    private_key: rsa.RSAPrivateKey):
        super().__init__(
            exchange_api_base,
            key_id,
            private_key,
        )
        self.key_id = key_id
        if _kalshi_key is not None:
            # the id the key's own source names wins over the caller's: the id
            # travels with the key, so no process pairs a new key with an old id
            self.key_id = _kalshi_key.key_id_for(private_key, key_id)
        self.private_key = private_key
        self.exchange_url = "/exchange"
        self.markets_url = "/markets"
        self.events_url = "/events"
        self.series_url = "/series"
        self.portfolio_url = "/portfolio"
        self.events_orders_url = self.portfolio_url + "/events/orders"

    def logout(self,):
        result = self.post("/logout")
        return result

    def get_exchange_status(self,):
        result = self.get(self.exchange_url + "/status")
        return result

    # market endpoints!

    def get_markets(self,
                        limit:Optional[int]=None,
                        cursor:Optional[str]=None,
                        event_ticker:Optional[str]=None,
                        series_ticker:Optional[str]=None,
                        max_close_ts:Optional[int]=None,
                        min_close_ts:Optional[int]=None,
                        status:Optional[str]=None,
                        tickers:Optional[str]=None,
                            ):
        query_string = self.query_generation(params={k: v for k,v in locals().items()})
        dictr = self.get(self.markets_url+query_string)
        return dictr

    def get_market_url(self, 
                        ticker:str):
        return self.markets_url+'/'+ticker

    def get_market(self, 
                    ticker:str):
        market_url = self.get_market_url(ticker=ticker)
        dictr = self.get(market_url)
        return dictr

    def get_event(self,
                    event_ticker:str):
        dictr = self.get(self.events_url+'/'+event_ticker)
        return dictr

    def get_events(self,
                    limit:Optional[int]=None,
                    cursor:Optional[str]=None,
                    status:Optional[str]=None,
                    series_ticker:Optional[str]=None,
                    ):
        # Returns a series' events newest-first. Used by the weekly one-touch
        # bot, whose event tickers are DISCOVERED rather than computed, to
        # sweep orphaned orders on recently-rolled events.
        # (with_nested_markets is deliberately omitted: it is a lowercase-bool
        # query param and query_generation would stringify Python's True.)
        query_string = self.query_generation(params={k: v for k,v in locals().items()})
        dictr = self.get(self.events_url+query_string)
        return dictr

    def get_series(self, 
                    series_ticker:str):
        dictr = self.get(self.series_url+'/'+series_ticker)
        return dictr

    def get_market_history(self, 
                            ticker:str,
                            limit:Optional[int]=None,
                            cursor:Optional[str]=None,
                            max_ts:Optional[int]=None,
                            min_ts:Optional[int]=None,
                            ):
        relevant_params = {k: v for k,v in locals().items() if k!= 'ticker'}                            
        query_string = self.query_generation(params = relevant_params)
        market_url = self.get_market_url(ticker = ticker)
        dictr = self.get(market_url + '/history' + query_string)
        return dictr

    def get_orderbook(self, 
                        ticker:str,
                        depth:Optional[int]=None,
                        ):
        relevant_params = {k: v for k,v in locals().items() if k!= 'ticker'}                            
        query_string = self.query_generation(params = relevant_params)
        market_url = self.get_market_url(ticker = ticker)
        dictr = self.get(market_url + "/orderbook" + query_string)
        return dictr

    def get_trades(self,
                    ticker:Optional[str]=None,
                    limit:Optional[int]=None,
                    cursor:Optional[str]=None,
                    max_ts:Optional[int]=None,
                    min_ts:Optional[int]=None,
                    ):
        query_string = self.query_generation(params={k: v for k,v in locals().items()})
        if ticker != None:
            if len(query_string):
                query_string += '&'
            else:
                query_string += '?'
            query_string += "ticker="+str(ticker)
            
        trades_url = self.markets_url + '/trades'
        dictr = self.get(trades_url + query_string)
        return dictr

    # portfolio endpoints!

    def get_balance(self,):
        dictr = self.get(self.portfolio_url+'/balance')
        return dictr

    # ==================================================================
    # V2 order endpoints (migrated 2026-06). Kalshi retired the legacy
    # POST/DELETE /portfolio/orders* mutation endpoints (now HTTP 410 Gone)
    # in favor of /portfolio/events/orders*. See docs.kalshi.com/changelog
    # (2026-04-22 new V2 endpoints; 2026-06-18 legacy deprecation).
    #
    # These methods keep the LEGACY call signatures (side=yes/no,
    # action=buy/sell, yes_price/no_price in integer cents, integer count,
    # type=limit/market, post_only, expiration_ts) so the trading bots'
    # call sites are unchanged. Legacy params are translated here to the V2
    # single-YES-book shape: side=bid/ask, one dollar-string `price` quoted
    # on the YES leg, string `count`, and the now-required `time_in_force`
    # and `self_trade_prevention_type`.
    #
    # YES-book mapping (Kalshi: bid=buy YES, ask=sell YES; selling YES is
    # economically buying NO at 1-price):
    #     buy  YES -> side=bid, price = yes_price
    #     sell YES -> side=ask, price = yes_price
    #     buy  NO  -> side=ask, price = 100 - no_price   (cents)
    #     sell NO  -> side=bid, price = 100 - no_price   (cents)
    # ==================================================================

    @staticmethod
    def _cents_to_dollar_str(cents) -> str:
        """Integer cents -> exact dollar string: 45 -> '0.45', 5 -> '0.05',
        99 -> '0.99'. Integer math (no float) so prices land on the penny tick."""
        c = int(round(float(cents)))
        sign = '-' if c < 0 else ''
        c = abs(c)
        return f"{sign}{c // 100}.{c % 100:02d}"

    def _build_v2_order_body(self,
                             ticker, side, action='buy', count=None,
                             type='limit', yes_price=None, no_price=None,
                             post_only=None, expiration_ts=None,
                             client_order_id=None, time_in_force=None,
                             self_trade_prevention_type=None,
                             exchange_index=None,
                             price_dollars=None,
                             order_group_id=None,
                             **_ignored):
        """Translate legacy create_order kwargs into a V2 events/orders body.
        `_ignored` absorbs legacy-only params (buy_max_cost, sell_position_floor)
        that V2 does not support and the bots no longer pass. order_group_id
        (2026-12-12, the IMM's ORDER GROUPS): the order joins that group, which
        Kalshi cancels whole once its fills pass the group's contracts limit
        in 15 s; None keeps the field off the wire (every other bot)."""
        s = (side or '').strip().lower()
        a = (action or 'buy').strip().lower()
        if s == 'yes':
            if yes_price is None:
                raise ValueError("create_order: yes_price required for side='yes'")
            cents = int(yes_price)
            book_side = 'bid' if a == 'buy' else 'ask'
        elif s == 'no':
            if no_price is None:
                raise ValueError("create_order: no_price required for side='no'")
            cents = 100 - int(no_price)      # buy NO == sell YES at (1 - price)
            book_side = 'ask' if a == 'buy' else 'bid'
        else:
            raise ValueError(f"create_order: unknown side {side!r} (expected 'yes'/'no')")
        if count is None:
            raise ValueError("create_order: count required")

        stp = (self_trade_prevention_type
               or os.environ.get('KALSHI_STP_TYPE', 'taker_at_cross'))

        body = {
            'ticker': ticker,
            'side': book_side,
            'count': f"{float(count):.2f}",            # V2 count is a string
            'self_trade_prevention_type': stp,
        }

        if (type or 'limit').strip().lower() == 'market':
            # V2 has no market-order type. A crossing-IOC emulation would sweep
            # the book with NO slippage cap (legacy buy_max_cost/
            # sell_position_floor have no equivalent here), risking a
            # catastrophic fill. No bot places market orders, so fail loudly
            # rather than silently ship an unprotected sweep.
            raise NotImplementedError(
                "create_order(type='market') is not supported on the V2 endpoint; "
                "use a limit price with time_in_force='immediate_or_cancel' plus an "
                "explicit slippage cap instead.")
        # price_dollars: an exact sub-penny YES price ("0.1915") for markets
        # whose price step is finer than a cent (IMM sub-penny join,
        # 2026-09-26); yes_price/no_price still decide the book side above.
        body['price'] = (str(price_dollars) if price_dollars is not None
                         else self._cents_to_dollar_str(cents))
        tif = time_in_force or 'good_till_canceled'
        body['time_in_force'] = tif
        # expiration_time (unix SECONDS) is only valid with good_till_canceled
        if expiration_ts is not None and tif == 'good_till_canceled':
            body['expiration_time'] = int(expiration_ts)

        if client_order_id is not None:
            body['client_order_id'] = client_order_id
        if post_only:
            body['post_only'] = True
        # Exchange sharding (2026-08-24): crypto markets live on exchange_index 2
        # and this route defaults to shard 0 (omitted != auto-route here, despite
        # the docs) -> 404 on every shard-2 create. -1 = auto-route by ticker.
        # None keeps the field off the wire for shard-0-only callers (IMM etc.).
        if exchange_index is not None:
            body['exchange_index'] = int(exchange_index)
        if order_group_id:
            body['order_group_id'] = str(order_group_id)
        return body

    @staticmethod
    def _wrap_v2_order_response(v2):
        """Reshape the flat V2 create response (order_id, fill_count, ...) into
        the legacy {'order': {...}} envelope the bots read, while also exposing
        the flat keys at top level for any caller that reads them directly."""
        if not isinstance(v2, dict):
            return {'order': {}, 'raw': v2}
        return {'order': dict(v2), **v2}

    def create_order(self,
                        ticker:str,
                        client_order_id:str=None,
                        side:str=None,
                        action:str='buy',
                        count:int=None,
                        type:str='limit',
                        yes_price:Optional[int]=None,
                        no_price:Optional[int]=None,
                        post_only:Optional[bool]=None,
                        expiration_ts:Optional[int]=None,
                        sell_position_floor:Optional[int]=None,
                        buy_max_cost:Optional[int]=None,
                        time_in_force:Optional[str]=None,
                        self_trade_prevention_type:Optional[str]=None,
                        exchange_index:Optional[int]=None,
                        price_dollars:Optional[str]=None,
                        order_group_id:Optional[str]=None,
                        ):
        body = self._build_v2_order_body(
            ticker=ticker, side=side, action=action, count=count, type=type,
            yes_price=yes_price, no_price=no_price, post_only=post_only,
            expiration_ts=expiration_ts, client_order_id=client_order_id,
            time_in_force=time_in_force,
            self_trade_prevention_type=self_trade_prevention_type,
            exchange_index=exchange_index, price_dollars=price_dollars,
            order_group_id=order_group_id)
        print(f"[create_order->V2] {body}")
        order_json = json.dumps(body)
        result = self.post(path=self.events_orders_url, body=order_json)
        return self._wrap_v2_order_response(result)

    # ---- order groups (2026-12-12, the IMM's ORDER GROUPS) ----------------
    # A group belongs to one exchange index (shard); an order joins it with
    # order_group_id on create. Once the group's fills pass contracts_limit
    # inside a rolling 15 s (3 s on demo), Kalshi cancels every order in it
    # and refuses new ones (400 exceeded_order_group_contracts_limit) until
    # it is reset; deleting it cancels whatever still rests in it.

    def create_order_group(self, contracts_limit:int, exchange_index:int=0):
        body = json.dumps({'contracts_limit': int(contracts_limit),
                           'exchange_index': int(exchange_index)})
        return self.post(path=self.portfolio_url + '/order_groups/create', body=body)

    def get_order_group(self, order_group_id:str):
        return self.get(self.portfolio_url + '/order_groups/' + order_group_id)

    def delete_order_group(self, order_group_id:str, exchange_index:int=0):
        # Kalshi answers a delete with an EMPTY 200, which self.delete's
        # response.json() would raise on
        path = self.portfolio_url + '/order_groups/' + order_group_id
        self.rate_limit()
        response = self._http().delete(
            self.host + path, headers=self.request_headers("DELETE", path),
            params={'exchange_index': int(exchange_index)}, timeout=self.http_timeout)
        self.raise_if_bad_response(response)
        try:
            return response.json() if response.content else {}
        except ValueError:
            return {}

    def batch_create_orders(self, orders:list):
        """V2 batch create. Each item is a legacy-style order dict (same kwargs
        as create_order); translated to the V2 shape. Unused by the bots today;
        migrated for correctness."""
        v2_orders = [self._build_v2_order_body(**o) for o in orders]
        orders_json = json.dumps({'orders': v2_orders})
        result = self.post(path=self.events_orders_url + '/batched', body=orders_json)
        return result

    def decrease_order(self, order_id:str, reduce_by:int):
        decrease_json = json.dumps({'reduce_by': reduce_by})
        result = self.post(path=self.events_orders_url + '/' + order_id + '/decrease',
                           body=decrease_json)
        return result

    def cancel_order(self, order_id:str, exchange_index:Optional[int]=None,
                     market_ticker:Optional[str]=None):
        # Exchange sharding: this DELETE defaults to shard 0 and 404s for
        # orders resting on another shard (crypto = 2), which callers would
        # misread as "already gone". exchange_index=-1 + market_ticker
        # auto-routes; both omitted = legacy shard-0 behavior.
        params = {}
        if exchange_index is not None:
            params['exchange_index'] = int(exchange_index)
        if market_ticker is not None:
            params['market_ticker'] = market_ticker
        result = self.delete(path=self.events_orders_url + '/' + order_id,
                             params=params)
        return result

    def amend_order(self, order_id:str, ticker:str, book_side:str,
                    yes_price_cents:int, total_count:float,
                    client_order_id:Optional[str]=None,
                    updated_client_order_id:Optional[str]=None):
        """V2 amend (docs: POST /portfolio/events/orders/{id}/amend, added
        for the 2026-08-02 requote-downtime fix): update a resting order's
        price and/or max-fillable count IN PLACE. The order KEEPS its
        order_id (ownership/fill matching unaffected). V2 count semantics:
        `total_count` = already-filled + desired resting remainder. Side and
        ticker cannot change; expiration_time cannot be extended; there is
        NO post_only on amend, so callers must never price through the
        opposite touch (a fast race can still take — bounded upstream by
        the join clamp). Queue position is forfeited on price changes
        (irrelevant for pro-rata reward scoring)."""
        body = {
            'ticker': ticker,
            'side': book_side,                        # 'bid' / 'ask'
            'price': self._cents_to_dollar_str(yes_price_cents),
            'count': f"{float(total_count):.2f}",
        }
        if client_order_id is not None:
            body['client_order_id'] = client_order_id
        if updated_client_order_id is not None:
            body['updated_client_order_id'] = updated_client_order_id
        print(f"[amend_order->V2] {order_id} {body}")
        result = self.post(path=self.events_orders_url + '/' + order_id + '/amend',
                           body=json.dumps(body))
        return self._wrap_v2_order_response(result)

    def batch_cancel_orders(self, order_ids:list):
        """Cancel multiple orders. The V2 batch-cancel endpoint requires a
        request body, which the base delete() cannot send; since no bot uses
        this path (they hasattr-gate on `cancel_orders`, which this client does
        not define, and fall back to per-id cancel), loop per-id cancel_order —
        always correct, no body needed."""
        return [self.cancel_order(oid) for oid in order_ids]

    def batch_cancel_v2(self, items: list):
        """DELETE /portfolio/events/orders/batched, the V2 batch cancel
        (incentive_mm's fast pull, 2026-11-15). items: (order_id,
        market_ticker) pairs, at most 20; every entry carries its
        market_ticker, so Kalshi routes it to the order's shard (exchange_index
        left out = auto-route). The base delete() cannot send a body, so the
        request is built here. Returns the response JSON, {"orders":
        [{order_id, reduced_by, ts_ms, error: {code, message, details} |
        None}, ...]}: not atomic -- an entry's error leaves the others done.
        Kalshi bills 2 write tokens an entry, as for a single cancel."""
        orders = []
        for it in items:
            d = {'order_id': str(it[0])}
            if len(it) > 1 and it[1]:
                d['market_ticker'] = str(it[1])
            orders.append(d)
        path = self.events_orders_url + '/batched'
        self.rate_limit()
        response = self._http().request(
            'DELETE', self.host + path, data=json.dumps({'orders': orders}),
            headers=self.request_headers('DELETE', path),
            timeout=self.http_timeout)
        self.raise_if_bad_response(response)
        return response.json()

    # ==================================================================
    # V2 read-side normalization (migrated 2026-07-02). The same V2
    # migration wave that retired the legacy order-mutation endpoints
    # (410 Gone, see create_order above) also renamed the READ fields:
    #   positions: position -> position_fp (signed fixed-point string)
    #   orders:    count / filled_count / remaining_count ->
    #              initial_count_fp / fill_count_fp / remaining_count_fp;
    #              side/action now report the YES-book leg (a buy-NO order
    #              reads side=yes, action=sell) with the outcome side moved
    #              to `outcome_side`
    #   fills:     count -> count_fp; same YES-book side/action semantics
    # Legacy reads like p.get('position', 0) silently defaulted to zero,
    # which disabled every position-cap layer in the bots (2026-07-02 LAX
    # post-mortem: 196 contracts filled against a 150 cap).
    #
    # These helpers restore the legacy view ADDITIVELY: V2 keys are never
    # removed or renamed (several scripts read *_fp / *_dollars natively),
    # envelope keys (cursor, ...) are preserved, and synthesized counts are
    # NUMERIC floats — contract quantities are fractional post-migration.
    # One deliberate overwrite: orders'/fills' `side` and `action` are
    # rewritten to the legacy customer view ('buy' means we bought the
    # `side` outcome). Downstream P&L SQL (analysis/kxhigh/sql/
    # 90_ab_hi_no_report.sql) computes cash flow from fills.action and was
    # sign-flipped by the V2 semantics; KXHIGH_fills is truncate-rebuilt
    # nightly so it self-heals from this rewrite. The raw V2 view stays
    # available in book_side/outcome_side. KXHIGH_fills_live.action holds
    # mixed semantics across the 2026-07-02 cutover (not computed on).
    # ==================================================================

    @staticmethod
    def _fp_float(v):
        """Fixed-point string -> float ('-196.74' -> -196.74); None if absent/bad."""
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _customer_side_action(item):
        """(side, action) in legacy customer view, derived from the V2
        YES-book fields: we bought the outcome iff we were on the book side
        that acquires it (yes<->bid, no<->ask). Returns (None, None) when
        the V2 fields are missing so callers leave the item untouched."""
        outcome = item.get('outcome_side')
        book = item.get('book_side')
        if outcome in ('yes', 'no') and book in ('bid', 'ask'):
            action = 'buy' if (outcome == 'yes') == (book == 'bid') else 'sell'
            return outcome, action
        return None, None

    @classmethod
    def _normalize_position(cls, p):
        if isinstance(p, dict) and 'position' not in p:
            f = cls._fp_float(p.get('position_fp'))
            if f is not None:
                p['position'] = f
        return p

    @classmethod
    def _normalize_order(cls, o):
        if not isinstance(o, dict):
            return o
        for legacy, fp in (('count', 'initial_count_fp'),
                           ('filled_count', 'fill_count_fp'),
                           ('remaining_count', 'remaining_count_fp')):
            if legacy not in o:
                f = cls._fp_float(o.get(fp))
                if f is not None:
                    o[legacy] = f
        side, action = cls._customer_side_action(o)
        if side is not None:
            o['side'], o['action'] = side, action
        return o

    @classmethod
    def _normalize_fill(cls, f):
        if isinstance(f, dict):
            side, action = cls._customer_side_action(f)
            if side is not None:
                f['side'], f['action'] = side, action
        return f

    def get_fills(self,
                        ticker:Optional[str]=None,
                        order_id:Optional[str]=None,
                        min_ts:Optional[int]=None,
                        max_ts:Optional[int]=None,
                        limit:Optional[int]=None,
                        cursor:Optional[str]=None):

        fills_url = self.portfolio_url + '/fills'
        query_string = self.query_generation(params={k: v for k,v in locals().items()})
        dictr = self.get(fills_url + query_string)
        if isinstance(dictr, dict):
            for f in dictr.get('fills') or []:
                self._normalize_fill(f)
        return dictr

    def get_orders(self,
                        ticker:Optional[str]=None,
                        event_ticker:Optional[str]=None,
                        min_ts:Optional[int]=None,
                        max_ts:Optional[int]=None,
                        status:Optional[str]=None,
                        limit:Optional[int]=None,
                        cursor:Optional[str]=None
                        ):
        orders_url = self.portfolio_url + '/orders'
        query_string = self.query_generation(params={k: v for k,v in locals().items()})
        dictr = self.get(orders_url + query_string)
        if isinstance(dictr, dict):
            for o in dictr.get('orders') or []:
                self._normalize_order(o)
        return dictr

    def get_queue_positions(self,
                            market_tickers:Optional[str]=None,
                            event_ticker:Optional[str]=None,
                            subaccount:Optional[int]=None):
        """GET /portfolio/orders/queue_positions (docs, checked 2026-10-17):
        {"queue_positions": [{"order_id", "market_ticker",
        "queue_position_fp"}]} -- the contracts that must match before each
        resting order gets a fill. `market_tickers` is comma-separated."""
        query_string = self.query_generation(params={k: v for k,v in locals().items()})
        return self.get(self.portfolio_url + '/orders/queue_positions' + query_string)

    def get_order(self,
                    order_id:str):
        orders_url = self.portfolio_url + '/orders'
        dictr = self.get(orders_url + '/' +  order_id)
        if isinstance(dictr, dict):
            self._normalize_order(dictr.get('order'))
        return dictr

    def get_positions(self,
                        limit:Optional[int]=None,
                        cursor:Optional[str]=None,
                        settlement_status:Optional[str]=None,
                        ticker:Optional[str]=None,
                        event_ticker:Optional[str]=None,
                        ):
        positions_url = self.portfolio_url + '/positions'
        query_string = self.query_generation(params={k: v for k,v in locals().items()})
        dictr = self.get(positions_url + query_string)
        if isinstance(dictr, dict):
            for p in dictr.get('market_positions') or []:
                self._normalize_position(p)
        return dictr

    def get_portfolio_settlements(self,
                                    limit:Optional[int]=None,
                                    cursor:Optional[str]=None,):

        positions_url = self.portfolio_url + '/settlements'
        query_string = self.query_generation(params={k: v for k,v in locals().items()})
        dictr = self.get(positions_url + query_string)
        return dictr