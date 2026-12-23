"""CRT v4 kuralları (uygulama ve Excel ile aynı). Satırlar: dict(t, h, l, c, qv), t = mum açılış zamanı (ms, UTC)."""
DAY, HOUR = 86_400_000, 3_600_000

DEFAULTS = dict(ATR_N=14, StopATR=0.25, MinAralik=0.5, TrendN=50, VolMult=1.2, ConfK=12, TPR=2.0,
                MMR=0.01, MinPay=0.01)


def sma_at(rows, i, n):
    if i - n + 1 < 0:
        return None
    return sum(r["c"] for r in rows[i - n + 1:i + 1]) / n


def signal(rows, d, btc, C, partial=False):
    """Günlük mum d (sweep mumu) için v4 sinyali. partial=True: açık mum, hacim kontrolü yok."""
    if d < max(C["TrendN"] - 1, 20, C["ATR_N"]) or d >= len(rows):
        return dict(side=0, passed=False, why="Yetersiz geçmiş")
    m2, m1 = rows[d], rows[d - 1]
    bear = m2["h"] > m1["h"] and m2["c"] < m1["h"] and m2["c"] > m1["l"]
    bull = m2["l"] < m1["l"] and m2["c"] > m1["l"] and m2["c"] < m1["h"]
    if bear == bull:
        return dict(side=0, passed=False, why="Sweep yok")
    side = 1 if bull else -1
    eq = (m1["h"] + m1["l"]) / 2
    atr = sum(r["h"] - r["l"] for r in rows[d - C["ATR_N"] + 1:d + 1]) / C["ATR_N"]
    sma = sma_at(rows, d, C["TrendN"])
    bi = next((i for i, r in enumerate(btc) if r["t"] == m2["t"]), -1)
    bs = sma_at(btc, bi, C["TrendN"]) if bi >= 0 else None
    bc = btc[bi]["c"] if bi >= 0 else None
    va = sum(r["qv"] for r in rows[d - 20:d]) / 20
    import datetime as _dt
    dow = _dt.datetime.fromtimestamp(m2["t"] / 1000, _dt.timezone.utc).weekday()  # 0 = Pazartesi
    checks = [
        ("EQ geçilmemiş", side * (eq - m2["c"]) > 0),
        ("Aralık", atr > 0 and (m1["h"] - m1["l"]) / atr >= C["MinAralik"]),
        ("Coin trendi", sma is not None and side * (m2["c"] / sma - 1) > 0),
        ("BTC trendi", bs is not None and side * (bc / bs - 1) > 0),
        ("Hafta içi", dow < 5),
    ]
    if not partial:
        checks.append(("Hacim", va > 0 and m2["qv"] / va < C["VolMult"]))
    stop = m2["l"] - C["StopATR"] * atr if side > 0 else m2["h"] + C["StopATR"] * atr
    failed = [n for n, ok in checks if not ok]
    return dict(side=side, passed=not failed, failed=failed, t=m2["t"], stop=stop, atr=atr, eq=eq)


def confirm(sig, hours, C, now):
    """Sinyal gününden sonraki 24 saatte 1 saatlik onay. hours: 1s mumlar (sinyal günü kapanışından itibaren)."""
    K, side, stop = C["ConfK"], sig["side"], sig["stop"]
    H = [r for r in hours if sig["t"] + DAY <= r["t"] < sig["t"] + 2 * DAY and r["t"] + HOUR <= now]
    for j, b in enumerate(H):
        if j >= K:
            prev = H[j - K:j]
            if (side > 0 and b["c"] > max(r["h"] for r in prev)) or (side < 0 and b["c"] < min(r["l"] for r in prev)):
                entry = b["c"]
                tp = entry + side * C["TPR"] * abs(entry - stop)
                return dict(state="onay", at=b["t"] + HOUR, entry=entry, tp=tp)
        if (side > 0 and b["l"] <= stop) or (side < 0 and b["h"] >= stop):
            return dict(state="iptal", at=b["t"] + HOUR)
    if len(H) >= 24 or now >= sig["t"] + 2 * DAY:
        return dict(state="sure")
    return dict(state="bekliyor")


def safe_leverage(side, entry, stop, C):
    sr = stop / entry
    try:
        x = 1 / (1 - (sr - C["MinPay"]) * (1 - C["MMR"])) if side > 0 else 1 / ((sr + C["MinPay"]) * (1 + C["MMR"]) - 1)
    except ZeroDivisionError:
        return 0
    return max(0, min(125, int(x))) if x > 0 else 0
