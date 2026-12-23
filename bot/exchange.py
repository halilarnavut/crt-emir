"""Binance USDⓈ-M vadeli REST istemcisi (sadece requests). Stop ve hedef emirleri Aralık 2025'ten beri
/fapi/v1/algoOrder uç noktasıyla verilir (eski /fapi/v1/order bu tipleri -4120 hatasıyla reddeder)."""
import hashlib, hmac, math, time, urllib.parse
import requests

LIVE = "https://fapi.binance.com"
DEMO = "https://demo-fapi.binance.com"


class BinanceError(Exception):
    pass


def _get(base, path, params=None, timeout=20):
    for attempt in range(4):
        try:
            r = requests.get(base + path, params=params or {}, timeout=timeout)
        except requests.RequestException as e:
            if attempt == 3:
                raise BinanceError(f"Bağlantı hatası: {e}")
            time.sleep(2 * (attempt + 1)); continue
        if r.status_code in (418, 429) and attempt < 3:
            time.sleep(5 * (attempt + 1)); continue
        if r.status_code != 200:
            raise BinanceError(f"{path} {r.status_code}: {r.text[:200]}")
        return r.json()


class MarketData:
    """Herkese açık veri: sinyaller her zaman gerçek piyasa verisinden hesaplanır."""
    def __init__(self, base=LIVE):
        self.base = base

    def klines(self, sym, iv, limit, start=None):
        p = {"symbol": sym, "interval": iv, "limit": limit}
        if start is not None:
            p["startTime"] = int(start)
        return [dict(t=k[0], o=float(k[1]), h=float(k[2]), l=float(k[3]), c=float(k[4]), qv=float(k[7]))
                for k in _get(self.base, "/fapi/v1/klines", p)]

    def universe(self, min_vol_musd):
        info = _get(self.base, "/fapi/v1/exchangeInfo")
        tk = _get(self.base, "/fapi/v1/ticker/24hr")
        vol = {t["symbol"]: float(t["quoteVolume"]) for t in tk}
        syms = [s["symbol"] for s in info["symbols"] if s.get("contractType") == "PERPETUAL"
                and s.get("quoteAsset") == "USDT" and s.get("status") == "TRADING"]
        syms = [s for s in syms if vol.get(s, 0) >= min_vol_musd * 1e6]
        return sorted(syms, key=lambda s: -vol[s]), vol

    def price(self, sym):
        return float(_get(self.base, "/fapi/v1/ticker/price", {"symbol": sym})["price"])


class Binance:
    """İmzalı işlem uçları. Anahtarda sadece 'Vadeli işlem' izni olmalı, para çekme izni KAPALI olmalı."""
    def __init__(self, key, secret, base=LIVE):
        self.key, self.secret, self.base = key, secret.encode(), base
        self.s = requests.Session(); self.s.headers["X-MBX-APIKEY"] = key
        self._filters = None

    def _req(self, method, path, params=None):
        p = dict(params or {}); p["timestamp"] = int(time.time() * 1000); p["recvWindow"] = 10000
        q = urllib.parse.urlencode(p)
        q += "&signature=" + hmac.new(self.secret, q.encode(), hashlib.sha256).hexdigest()
        r = self.s.request(method, f"{self.base}{path}?{q}", timeout=20)
        data = r.json() if r.text else {}
        if r.status_code != 200:
            raise BinanceError(f"{method} {path}: {data.get('code')} {data.get('msg')}")
        return data

    # --- yardımcılar ---
    def filters(self, sym):
        if self._filters is None:
            info = _get(self.base, "/fapi/v1/exchangeInfo"); self._filters = {}
            for s in info["symbols"]:
                f = {x["filterType"]: x for x in s["filters"]}
                self._filters[s["symbol"]] = dict(
                    tick=float(f["PRICE_FILTER"]["tickSize"]), step=float(f["MARKET_LOT_SIZE"]["stepSize"]),
                    minq=float(f["MARKET_LOT_SIZE"]["minQty"]), maxq=float(f["MARKET_LOT_SIZE"]["maxQty"]),
                    minnot=float(f.get("MIN_NOTIONAL", {}).get("notional", 5)))
        return self._filters[sym]

    @staticmethod
    def _fmt(x, step):
        dec = max(0, -int(math.floor(math.log10(step)))) if step < 1 else 0
        return f"{x:.{dec}f}"

    def round_qty(self, sym, q):
        f = self.filters(sym); q = math.floor(q / f["step"] + 1e-9) * f["step"]
        return min(q, f["maxq"]), self._fmt(min(q, f["maxq"]), f["step"])

    def round_price(self, sym, p):
        f = self.filters(sym); p = round(p / f["tick"]) * f["tick"]
        return p, self._fmt(p, f["tick"])

    # --- hesap ---
    def check_one_way(self):
        if self._req("GET", "/fapi/v1/positionSide/dual").get("dualSidePosition"):
            raise BinanceError("Hesap 'Hedge' modunda. Bot 'One-way' (tek yönlü) mod ister: Binance vadeli ayarlarından değiştir.")

    def balance(self):
        for a in self._req("GET", "/fapi/v2/balance"):
            if a["asset"] == "USDT":
                return float(a["balance"]), float(a["availableBalance"])
        return 0.0, 0.0

    def positions(self):
        return {p["symbol"]: float(p["positionAmt"]) for p in self._req("GET", "/fapi/v2/positionRisk") if float(p["positionAmt"]) != 0}

    def realized(self, sym, since_ms):
        """Pozisyon açılışından beri gerçekleşen kâr/zarar (komisyon düşülmüş) ve son çıkış fiyatı."""
        tr = self._req("GET", "/fapi/v1/userTrades", {"symbol": sym, "startTime": int(since_ms) - 60_000, "limit": 1000})
        pnl = sum(float(t["realizedPnl"]) - float(t["commission"]) for t in tr)
        exits = [t for t in tr if float(t["realizedPnl"]) != 0]
        return pnl, (float(exits[-1]["price"]) if exits else None)

    # --- emirler ---
    def prepare(self, sym, lev):
        try:
            self._req("POST", "/fapi/v1/marginType", {"symbol": sym, "marginType": "ISOLATED"})
        except BinanceError as e:
            if "-4046" not in str(e):  # zaten izole
                raise
        self._req("POST", "/fapi/v1/leverage", {"symbol": sym, "leverage": int(lev)})

    def market(self, sym, side, qty_s, reduce=False):
        p = {"symbol": sym, "side": "BUY" if side > 0 else "SELL", "type": "MARKET", "quantity": qty_s, "newOrderRespType": "RESULT"}
        if reduce:
            p["reduceOnly"] = "true"
        return self._req("POST", "/fapi/v1/order", p)

    def protect(self, sym, side, stop, tp):
        """Pozisyonu kapatan stop ve hedef (closePosition=true, son işlem fiyatıyla tetiklenir)."""
        out = []
        for typ, px in (("STOP_MARKET", stop), ("TAKE_PROFIT_MARKET", tp)):
            _, ps = self.round_price(sym, px)
            out.append(self._req("POST", "/fapi/v1/algoOrder", {
                "algoType": "CONDITIONAL", "symbol": sym, "side": "SELL" if side > 0 else "BUY", "type": typ,
                "triggerPrice": ps, "closePosition": "true", "workingType": "CONTRACT_PRICE"}))
        return out

    def cancel_algos(self, sym):
        data = self._req("GET", "/fapi/v1/openAlgoOrders", {"symbol": sym}) or []
        if isinstance(data, dict):
            data = data.get("orders") or data.get("rows") or []
        for o in data:
            oid = o.get("algoId")
            if oid is not None:
                try:
                    self._req("DELETE", "/fapi/v1/algoOrder", {"symbol": sym, "algoId": oid})
                except BinanceError:
                    pass
