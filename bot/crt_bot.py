"""CRT v4 otomatik işlem botu (Binance USDⓈ-M vadeli).

Kullanım:
  python crt_bot.py            her saat başı çalışır (bilgisayar/sunucu açık kalmalı)
  python crt_bot.py --once     bir tur çalışır ve çıkar
  python crt_bot.py --durum    açık pozisyonları, adayları ve sonuçları gösterir
  python crt_bot.py --kapat    ACİL DUR: yeni işlemi durdurur ve bütün bot pozisyonlarını piyasadan kapatır
  python crt_bot.py --devam    acil durdan sonra yeni işlemlere yeniden izin verir

Modlar (config.ini > [genel] mod):
  kagit  : gerçek piyasa verisi, sahte para. Emir gönderilmez. API anahtarı gerekmez.
  demo   : Binance demo hesabı (demo-fapi.binance.com), sahte parayla gerçek emirler.
  gercek : gerçek hesap, gerçek para.
"""
import argparse, configparser, datetime as dt, json, os, sys, time, traceback
import requests

from strategy import DAY, HOUR, DEFAULTS, signal, confirm, safe_leverage
from exchange import MarketData, Binance, BinanceError, LIVE, DEMO

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "durum.json")
STOPFILE = os.path.join(HERE, "DUR")
LOG = os.path.join(HERE, "bot.log")
FEE = 0.0005  # taker komisyonu, kağıt modunda tahmin için


def utc(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc)


def tr(ms):
    return (utc(ms) + dt.timedelta(hours=3)).strftime("%d.%m %H:%M")


def day_key(ms):
    return utc(ms).strftime("%Y-%m-%d")


class Bot:
    def __init__(self, cfg, md=None, ex=None, now_fn=None):
        g = cfg["genel"]
        self.mode = g.get("mod", "kagit").strip().lower()
        self.risk = float(g.get("risk_yuzde", "0.5")) / 100
        self.lev_cap = int(g.get("kaldirac_ust", "10"))
        self.max_daily = int(g.get("gunluk_max_islem", "3"))
        self.max_open = int(g.get("max_acik_pozisyon", "6"))
        self.day_loss = float(g.get("gunluk_zarar_limiti_yuzde", "2")) / 100
        self.min_vol = float(g.get("min_hacim_milyon", "10"))
        self.timeout_d = int(g.get("zaman_asimi_gun", "7"))
        self.C = dict(DEFAULTS)
        self.md = md or MarketData(LIVE)
        self.now = now_fn or (lambda: int(time.time() * 1000))
        self.tg = cfg["telegram"] if cfg.has_section("telegram") else {}
        self.ex = ex
        if self.mode not in ("kagit", "demo", "gercek"):
            sys.exit(f"Bilinmeyen mod: {self.mode}. kagit, demo ya da gercek olmalı.")
        if self.mode == "gercek" and ex is None and g.get("gercek_onay", "HAYIR").strip().upper() != "EVET":
            sys.exit("Gerçek mod için config.ini içinde gercek_onay = EVET yazmalısın.")
        if self.ex is None and self.mode in ("demo", "gercek"):
            b = cfg["binance"]
            key, sec = b.get("api_key", "").strip(), b.get("api_secret", "").strip()
            if not key or not sec:
                sys.exit("config.ini içinde [binance] api_key ve api_secret boş. Kağıt modunda anahtar gerekmez.")
            self.ex = Binance(key, sec, DEMO if self.mode == "demo" else LIVE)
        self.st = self.load(float(g.get("kagit_bakiye", "1000")))

    # ---------- durum ----------
    def load(self, paper_bal):
        if os.path.exists(STATE):
            with open(STATE, encoding="utf8") as f:
                return json.load(f)
        return {"scan_day": None, "candidates": [], "positions": [], "closed": [], "paper_balance": paper_bal, "days": {}}

    def save(self):
        tmp = STATE + ".tmp"
        with open(tmp, "w", encoding="utf8") as f:
            json.dump(self.st, f, ensure_ascii=False, indent=1)
        os.replace(tmp, STATE)

    def log(self, msg, notify=False):
        line = f"{dt.datetime.now().strftime('%d.%m.%Y %H:%M:%S')} [{self.mode}] {msg}"
        print(line, flush=True)
        with open(LOG, "a", encoding="utf8") as f:
            f.write(line + "\n")
        if notify and self.tg.get("token") and self.tg.get("chat_id"):
            try:
                requests.post(f"https://api.telegram.org/bot{self.tg['token']}/sendMessage",
                              data={"chat_id": self.tg["chat_id"], "text": f"CRT bot ({self.mode}): {msg}"}, timeout=10)
            except requests.RequestException:
                pass

    def balance(self):
        if self.mode == "kagit":
            return self.st["paper_balance"]
        return self.ex.balance()[0]

    def today(self, now):
        k = day_key(now)
        d = self.st["days"].setdefault(k, {"opened": 0, "pnl": 0.0, "start_bal": None})
        if d["start_bal"] is None:
            d["start_bal"] = self.balance()
        return d

    # ---------- pozisyon yönetimi ----------
    def close_record(self, p, exit_px, why, now, pnl=None):
        if pnl is None:
            pnl = p["side"] * (exit_px - p["entry"]) * p["qty"] - FEE * (p["entry"] + exit_px) * p["qty"]
        r = pnl / p["risk_usdt"] if p["risk_usdt"] else 0
        p.update(exit=exit_px, closed_at=now, why=why, pnl=round(pnl, 4), R=round(r, 3))
        self.st["positions"].remove(p); self.st["closed"].append(p)
        self.today(now)["pnl"] += pnl
        if self.mode == "kagit":
            self.st["paper_balance"] += pnl
        self.log(f"KAPANDI {p['sym']} {'ALIŞ' if p['side'] > 0 else 'SATIŞ'} ({why}): {pnl:+.2f} USDT, {r:+.2f}R", True)

    def manage(self, now):
        live = self.ex.positions() if self.mode != "kagit" else None
        for p in list(self.st["positions"]):
            timeout = now >= p["opened_at"] + self.timeout_d * DAY
            if self.mode == "kagit":
                bars = [b for b in self.md.klines(p["sym"], "1h", 200, p["checked"]) if b["t"] + HOUR <= now]
                done = False
                for b in bars:
                    s, side = p["stop"], p["side"]
                    if (side > 0 and b["l"] <= s) or (side < 0 and b["h"] >= s):
                        self.close_record(p, s, "stop", b["t"] + HOUR); done = True; break
                    if (side > 0 and b["h"] >= p["tp"]) or (side < 0 and b["l"] <= p["tp"]):
                        self.close_record(p, p["tp"], "hedef", b["t"] + HOUR); done = True; break
                    p["checked"] = b["t"] + HOUR
                    if b["t"] + HOUR >= p["opened_at"] + self.timeout_d * DAY:
                        self.close_record(p, b["c"], "zaman aşımı", b["t"] + HOUR); done = True; break
                continue
            # demo / gerçek
            amt = live.get(p["sym"], 0.0)
            if amt == 0:
                self.ex.cancel_algos(p["sym"])
                try:
                    pnl, px = self.ex.realized(p["sym"], p["opened_at"])
                except (BinanceError, AttributeError):
                    pnl, px = None, None
                px = px or self.md.price(p["sym"])
                why = "hedef" if p["side"] * (px - p["entry"]) > 0 else "stop"
                self.close_record(p, px, why, now, pnl)
            elif timeout:
                self.ex.cancel_algos(p["sym"])
                qty_s = self.ex.round_qty(p["sym"], abs(amt))[1]
                o = self.ex.market(p["sym"], -p["side"], qty_s, reduce=True)
                self.close_record(p, float(o.get("avgPrice") or self.md.price(p["sym"])), "zaman aşımı", now)

    # ---------- tarama ----------
    def scan(self, now):
        syms, vol = self.md.universe(self.min_vol)
        btc = self.md.klines("BTCUSDT", "1d", self.C["TrendN"] + 12)
        btc = [r for r in btc if r["t"] < now]
        cands = []
        for s in syms:
            try:
                rows = btc if s == "BTCUSDT" else self.md.klines(s, "1d", self.C["TrendN"] + 12)
                rows = [r for r in rows if r["t"] < now]
                if len(rows) < 3 or rows[-1]["t"] + DAY <= now:  # son satır açık gün mumu olmalı
                    continue
                sg = signal(rows, len(rows) - 2, btc, self.C)
                if sg["side"] and sg["passed"]:
                    cands.append(dict(sym=s, side=sg["side"], stop=sg["stop"], t=sg["t"], vol=vol.get(s, 0), state="bekliyor"))
            except Exception as e:  # tek coin hatası taramayı durdurmasın
                self.log(f"{s} okunamadı: {e}")
        cands.sort(key=lambda c: -c["vol"])
        self.st["candidates"] = cands
        self.st["scan_day"] = day_key(now)
        self.log(f"Günlük tarama: {len(syms)} coin, {len(cands)} aday: " + ", ".join(f"{c['sym']} {'ALIŞ' if c['side'] > 0 else 'SATIŞ'}" for c in cands), True)

    # ---------- giriş ----------
    def can_open(self, now):
        d = self.today(now)
        if os.path.exists(STOPFILE):
            return "acil dur aktif"
        if d["opened"] >= self.max_daily:
            return "günlük işlem sınırı doldu"
        if len(self.st["positions"]) >= self.max_open:
            return "açık pozisyon sınırı doldu"
        if d["start_bal"] and d["pnl"] <= -self.day_loss * d["start_bal"]:
            return "günlük zarar sınırına ulaşıldı"
        return None

    def try_entries(self, now):
        for c in self.st["candidates"]:
            if c["state"] != "bekliyor":
                continue
            hours = self.md.klines(c["sym"], "1h", 48, c["t"] + DAY)
            cf = confirm(c, hours, self.C, now)
            if cf["state"] in ("iptal", "sure"):
                c["state"] = cf["state"]; continue
            if cf["state"] != "onay":
                continue
            c["state"] = "onay"
            if cf["at"] < now - 2 * HOUR:
                c["state"] = "kaçırıldı"; self.log(f"{c['sym']} onayı {tr(cf['at'])}'de gelmiş, bot o saatte çalışmıyordu: geçildi."); continue
            if any(p["sym"] == c["sym"] for p in self.st["positions"]):
                c["state"] = "zaten açık"; continue
            why = self.can_open(now)
            if why:
                c["state"] = "atlandı: " + why; self.log(f"{c['sym']} onay geldi ama {why}.", True); continue
            self.open(c, cf, now)

    def open(self, c, cf, now):
        side, stop = c["side"], c["stop"]
        px = cf["entry"] if self.mode == "kagit" else self.md.price(c["sym"])
        if side * (px - cf["entry"]) > 0.5 * abs(cf["entry"] - stop) or side * (px - stop) <= 0:
            c["state"] = "fiyat kaçtı"; self.log(f"{c['sym']}: fiyat onaydan beri çok hareket etti, girilmedi."); return
        lev = min(self.lev_cap, safe_leverage(side, px, stop, self.C))
        if lev < 1:
            c["state"] = "güvenli kaldıraç yok"; self.log(f"{c['sym']}: stop çok uzak, güvenli kaldıraç yok."); return
        bal = self.balance(); risk_usdt = bal * self.risk
        qty = risk_usdt / abs(px - stop)
        if qty * px / lev > bal * 0.9:
            c["state"] = "bakiye yetersiz"; self.log(f"{c['sym']}: marjin bakiyeyi aşıyor, girilmedi."); return
        if self.mode == "kagit":
            fill = px
        else:
            qty, qty_s = self.ex.round_qty(c["sym"], qty)
            f = self.ex.filters(c["sym"])
            if qty < f["minq"] or qty * px < f["minnot"]:
                c["state"] = "miktar çok küçük"; self.log(f"{c['sym']}: miktar borsanın alt sınırının altında, girilmedi."); return
            self.ex.prepare(c["sym"], lev)
            o = self.ex.market(c["sym"], side, qty_s)
            fill = float(o.get("avgPrice") or px)
        tp = fill + side * self.C["TPR"] * abs(fill - stop)
        if self.mode != "kagit":
            try:
                self.ex.protect(c["sym"], side, stop, tp)
            except BinanceError as e:  # koruma emri konamazsa pozisyonu hemen kapat
                self.ex.market(c["sym"], -side, self.ex.round_qty(c["sym"], qty)[1], reduce=True)
                c["state"] = "koruma hatası"; self.log(f"{c['sym']}: stop/hedef emri verilemedi ({e}), pozisyon kapatıldı.", True); return
        p = dict(sym=c["sym"], side=side, entry=fill, stop=stop, tp=tp, qty=qty, lev=lev, risk_usdt=risk_usdt,
                 opened_at=now, checked=cf["at"], signal_t=c["t"])
        self.st["positions"].append(p); self.today(now)["opened"] += 1; c["state"] = "açıldı"
        self.log(f"AÇILDI {c['sym']} {'ALIŞ' if side > 0 else 'SATIŞ'} {fill:g}, stop {stop:g}, hedef {tp:g}, miktar {qty:g}, {lev}x, risk {risk_usdt:.2f} USDT", True)

    # ---------- tur ----------
    def run_once(self):
        now = self.now()
        self.today(now)
        if self.st["positions"]:
            self.manage(now)
        if self.st["scan_day"] != day_key(now):
            self.scan(now)
        self.try_entries(now)
        self.save()

    def close_all(self):
        open(STOPFILE, "w").close()
        now = self.now()
        for p in list(self.st["positions"]):
            if self.mode == "kagit":
                self.close_record(p, self.md.price(p["sym"]), "acil dur", now)
            else:
                self.ex.cancel_algos(p["sym"])
                amt = self.ex.positions().get(p["sym"], 0.0)
                if amt:
                    o = self.ex.market(p["sym"], -p["side"], self.ex.round_qty(p["sym"], abs(amt))[1], reduce=True)
                    self.close_record(p, float(o.get("avgPrice") or self.md.price(p["sym"])), "acil dur", now)
                else:
                    self.st["positions"].remove(p)
        self.save(); self.log("ACİL DUR: bütün bot pozisyonları kapatıldı, yeni işlem yok. Devam için: python crt_bot.py --devam", True)

    def report(self):
        cl = self.st["closed"]; n = len(cl)
        print(f"Mod: {self.mode} | Bakiye: {self.balance():.2f} USDT | Acil dur: {'AÇIK' if os.path.exists(STOPFILE) else 'kapalı'}")
        print(f"Açık pozisyon: {len(self.st['positions'])}")
        for p in self.st["positions"]:
            print(f"  {p['sym']} {'ALIŞ' if p['side'] > 0 else 'SATIŞ'} giriş {p['entry']:g} stop {p['stop']:g} hedef {p['tp']:g} ({tr(p['opened_at'])})")
        print(f"Bugünkü adaylar ({self.st['scan_day']}): " + ", ".join(f"{c['sym']} [{c['state']}]" for c in self.st["candidates"]))
        if n:
            w = sum(1 for p in cl if p["pnl"] > 0)
            print(f"Kapanan: {n} işlem, kazanma %{100 * w / n:.0f}, toplam {sum(p['pnl'] for p in cl):+.2f} USDT, ortalama {sum(p['R'] for p in cl) / n:+.2f}R")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true"); ap.add_argument("--durum", action="store_true")
    ap.add_argument("--kapat", action="store_true"); ap.add_argument("--devam", action="store_true")
    a = ap.parse_args()
    cfg = configparser.ConfigParser()
    if not cfg.read(os.path.join(HERE, "config.ini"), encoding="utf8"):
        sys.exit("config.ini bulunamadı. config.ornek.ini dosyasını config.ini adıyla kopyalayıp düzenle.")
    bot = Bot(cfg)
    if a.durum:
        return bot.report()
    if a.kapat:
        return bot.close_all()
    if a.devam:
        if os.path.exists(STOPFILE):
            os.remove(STOPFILE)
        return bot.log("Acil dur kaldırıldı, yeni işlemlere izin var.", True)
    if bot.ex is not None:
        bot.ex.check_one_way()
    bot.log(f"Bot başladı. Risk %{bot.risk * 100:g}, kaldıraç üst sınırı {bot.lev_cap}x, günde en fazla {bot.max_daily} işlem.", True)
    while True:
        try:
            bot.run_once()
        except Exception as e:
            bot.log(f"HATA: {e}\n{traceback.format_exc()}", True)
        if a.once:
            break
        now = time.time()
        time.sleep(3600 - now % 3600 + 60)  # her saat başından 1 dakika sonra


if __name__ == "__main__":
    main()
