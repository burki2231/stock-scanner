"""Kağıt üzerinde (paper) portföy: önerilen her hisse kaydedilir, sonucu sonraki işlem günü hesaplanır.

Kayıtlar daytrade_state.json içindeki "trades" listesinde durur ve telefon sayfasındaki Portföy sekmesi okur.

Simülasyon kuralı (Strateji A): bildirim anındaki fiyattan girilir; sonraki 5 dk mumlarında
  - fiyat stop'a değerse -1R ile çıkılır,
  - Hedef 1'e değerse tamamı satılır (+1.5R),
  - ikisi de olmazsa gün sonu kapanışından çıkılır.
Aynı mumda hem stop hem hedef görünürse temkinli davranılır: stop sayılır.
Strateji B (kıyas için): aynısı ama Hedef 2'de çıkış.
Komisyon, spread ve kayma hesaba katılmaz; gerçekte sonuçlar biraz daha kötü olur.
"""
import os
import subprocess
from datetime import date

import numpy as np
import pandas as pd

from data import download_intraday


def record_pick(state, res, asof, session_date):
    """Önerilen hisseyi 'açık işlem' olarak kaydeder. Aynı gün aynı hisse ikinci kez yazılmaz."""
    tid = f"{session_date}-{res['ticker']}"
    trades = state.setdefault("trades", [])
    if any(t["id"] == tid for t in trades):
        return False
    p = res["plan"]
    trades.append({
        "id": tid, "date": str(session_date), "time": asof.strftime("%H:%M"), "ts": asof.isoformat(),
        "ticker": res["ticker"], "entry": round(float(p["entry"]), 4), "stop": round(float(p["stop"]), 4),
        "t1": round(float(p["t1"]), 4), "t2": round(float(p["t2"]), 4), "risk": round(float(p["risk"]), 4),
        "score": round(float(res["score"]), 1), "setups": list(res["setups"]),
        "gap": round(float(res["gap"]), 2),
        "rvol": None if np.isnan(res["rvol"]) else round(float(res["rvol"]), 2),
        "status": "open", "result_r": None,
    })
    return True


def simulate(trade, idf):
    """Önerinin ertesi gün sonucunu 5 dk mumlarından hesaplar. Veri yoksa None."""
    day = date.fromisoformat(trade["date"])
    dts = np.asarray(idf.index.date)
    bars = idf[dts == day]
    bars = bars[bars.index > pd.Timestamp(trade["ts"])]
    if len(bars) == 0:
        return None

    entry, stop, t1, t2, risk = (trade[k] for k in ("entry", "stop", "t1", "t2", "risk"))
    ex1 = ex2 = None
    mfe = mae = 0.0
    for hi, lo in zip(bars["High"].values, bars["Low"].values):
        mfe = max(mfe, (hi - entry) / risk)
        mae = min(mae, (lo - entry) / risk)
        if ex1 is None:
            if lo <= stop:
                ex1 = ("stop", stop)
            elif hi >= t1:
                ex1 = ("t1", t1)
        if ex2 is None:
            if lo <= stop:
                ex2 = ("stop", stop)
            elif hi >= t2:
                ex2 = ("t2", t2)
        if ex1 and ex2:
            break
    last_close = float(bars["Close"].iloc[-1])
    ex1 = ex1 or ("close", last_close)
    ex2 = ex2 or ("close", last_close)
    return {
        "status": ex1[0], "exit_price": round(float(ex1[1]), 4),
        "result_r": round((ex1[1] - entry) / risk, 2),
        "result_pct": round((ex1[1] / entry - 1) * 100, 2),
        "result_r_t2": round((ex2[1] - entry) / risk, 2),
        "t2_reached": ex2[0] == "t2",
        "mfe_r": round(mfe, 2), "mae_r": round(mae, 2), "settled": str(date.today()),
    }


def settle_trades(state, session_date):
    """Önceki günlerden kalan açık işlemlerin sonucunu hesaplar. Değişen işlem sayısını döner."""
    todo = [t for t in state.get("trades", []) if t["status"] == "open" and t["date"] < str(session_date)]
    if not todo:
        return 0
    intra = download_intraday(sorted({t["ticker"] for t in todo}), period="1mo")
    changed = 0
    for t in todo:
        idf = intra.get(t["ticker"])
        res = simulate(t, idf) if idf is not None else None
        if res:
            t.update(res)
            changed += 1
        elif (session_date - date.fromisoformat(t["date"])).days > 10:
            t["status"] = "nodata"
            changed += 1
    return changed


def git_push(paths, message):
    """Sadece GitHub Actions içinde: dosyayı hemen repoya yazar ki telefon sayfası anında görsün."""
    if not os.getenv("GITHUB_ACTIONS"):
        return
    try:
        def run(*a):
            return subprocess.run(a, check=True, capture_output=True, text=True)
        run("git", "config", "user.name", "scanner-bot")
        run("git", "config", "user.email", "scanner-bot@users.noreply.github.com")
        run("git", "add", *paths)
        if subprocess.run(["git", "diff", "--staged", "--quiet"]).returncode == 0:
            return
        run("git", "commit", "-m", message)
        run("git", "pull", "--rebase", "-q")
        run("git", "push", "-q")
    except Exception as e:
        print(f"[git] gönderilemedi: {e}")
