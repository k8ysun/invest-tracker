"""
投资组合模拟追踪器 —— 每日构建脚本

规则
- picks/ 下每个 CSV = 一个组合（可放子文件夹）。
- 信号日：文件名或文件夹名里的日期 (2026-11-23 / 20261123)，否则读表头 close_YYYY_MM_DD。
- 买入：信号日之后的第一个 NYSE 交易日，开盘价。
- 卖出：买入日 + 26 周，当天或之后的第一个交易日，开盘价。
- 收益用复权价（拆股 + 分红），按 weight 列加权（没有则等权），中途不调仓。
- 基准：SPY / QQQ / DIA，同样的买卖日和规则。

用法
  python tracker/build.py                # 正常运行（需要联网）
  python tracker/build.py --mock         # 用模拟行情（离线测试）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import zlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pandas_market_calendars as mcal

ROOT = Path(__file__).resolve().parent.parent
PICKS_DIR = Path(os.environ.get("PICKS_DIR", ROOT / "picks")).resolve()
CACHE_DIR = ROOT / "data" / "prices"
TEMPLATE = Path(__file__).resolve().parent / "template.html"

HOLD_WEEKS = 26
BENCHMARKS = [("SPY", "标普500"), ("QQQ", "纳斯达克100"), ("DIA", "道琼斯")]
TICKER_COLS = ("ticker", "symbol", "code", "股票代码", "代码")
WEIGHT_COLS = ("weight", "权重")
NAME_COLS = ("name", "名称")
# 这些列只是参考，不在明细表里显示
HIDDEN_COLS = re.compile(r"^(close_\d|buy_price|open_\d)", re.I)

CAL = mcal.get_calendar("NYSE")


# ---------------------------------------------------------------- 交易日历
def sessions(start: date, end: date) -> list[date]:
    return [d.date() for d in CAL.valid_days(start.isoformat(), end.isoformat())]


def next_session_after(d: date) -> date:
    return sessions(d + timedelta(days=1), d + timedelta(days=15))[0]


def first_session_on_or_after(d: date) -> date:
    return sessions(d, d + timedelta(days=15))[0]


CLOSE_LAG = timedelta(minutes=20)  # 收盘后等 20 分钟，Yahoo 才有当天的收盘价


def session_closes(start: date, end: date) -> list[tuple[date, datetime]]:
    """[(交易日, 收盘时刻 UTC)]，含提前收盘的半天交易日。"""
    sch = CAL.schedule(start_date=start.isoformat(), end_date=end.isoformat())
    return [(i.date(), c.to_pydatetime()) for i, c in zip(sch.index, sch["market_close"])]


def last_closed_session(now: datetime) -> date:
    """now 时刻已经收盘（+20 分钟）的最近一个交易日。盘中运行时不会把当天的盘中价当成收盘价。"""
    d = now.date()
    done = [s for s, c in session_closes(d - timedelta(days=15), d + timedelta(days=1)) if c + CLOSE_LAG <= now]
    return done[-1]


# ---------------------------------------------------------------- 读组合
DATE_RE = re.compile(r"(20\d{2})[-_]?([01]\d)[-_]?([0-3]\d)")
HEADER_DATE_RE = re.compile(r"^close_(20\d{2})_(\d{2})_(\d{2})$", re.I)


def find_col(df: pd.DataFrame, names) -> str | None:
    low = {c.lower().strip(): c for c in df.columns}
    for n in names:
        if n in low:
            return low[n]
    return None


def signal_date_for(path: Path, df: pd.DataFrame) -> date | None:
    # 1) 文件名 2) 上级文件夹名 3) 表头 close_YYYY_MM_DD
    for text in [path.stem] + [p.name for p in path.relative_to(PICKS_DIR).parents]:
        m = DATE_RE.search(text)
        if m:
            try:
                return date(int(m[1]), int(m[2]), int(m[3]))
            except ValueError:
                pass
    for c in df.columns:
        m = HEADER_DATE_RE.match(str(c).strip())
        if m:
            return date(int(m[1]), int(m[2]), int(m[3]))
    return None


def to_yahoo(t: str) -> str:
    return t.strip().upper().replace(".", "-").replace("/", "-")


def load_portfolios() -> tuple[list[dict], list[str]]:
    ports, errors = [], []
    for path in sorted(PICKS_DIR.rglob("*.csv")):
        rel = path.relative_to(PICKS_DIR).as_posix()
        try:
            df = pd.read_csv(path)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{rel}: 读不了这个文件（{e}）")
            continue
        if df.empty:
            continue
        tcol = find_col(df, TICKER_COLS) or df.columns[0]
        sig = signal_date_for(path, df)
        if sig is None:
            errors.append(f"{rel}: 找不到信号日期（文件名里写日期，或表头含 close_YYYY_MM_DD）")
            continue
        df = df[df[tcol].notna()].copy()
        df["_ticker"] = df[tcol].astype(str).map(to_yahoo)
        df = df[df["_ticker"] != ""].drop_duplicates("_ticker")
        wcol = find_col(df, WEIGHT_COLS)
        w = pd.to_numeric(df[wcol], errors="coerce") if wcol else pd.Series(1.0, index=df.index)
        w = w.fillna(0).clip(lower=0)
        if w.sum() <= 0:
            w = pd.Series(1.0, index=df.index)
        df["_w"] = w / w.sum()
        ncol = find_col(df, NAME_COLS)
        extra_cols = [
            c for c in df.columns
            if not c.startswith("_") and c not in (tcol, wcol, ncol) and not HIDDEN_COLS.match(str(c))
        ]
        buy = next_session_after(sig)
        sell = first_session_on_or_after(buy + timedelta(weeks=HOLD_WEEKS))
        ports.append({
            "id": rel[:-4],
            "file": rel,
            "signal_date": sig,
            "buy_date": buy,
            "sell_date": sell,
            "holdings": [
                {
                    "ticker": r["_ticker"],
                    "name": (str(r[ncol]) if ncol and pd.notna(r[ncol]) else ""),
                    "weight": float(r["_w"]),
                    "extra": {c: _jsonable(r[c]) for c in extra_cols},
                }
                for _, r in df.iterrows()
            ],
            "extra_cols": extra_cols,
        })
    return ports, errors


def _jsonable(v):
    if pd.isna(v):
        return None
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        return float(v)
    return str(v)


# ---------------------------------------------------------------- 行情
def fetch_yahoo(tickers: list[str], start: date, end: date) -> dict[str, pd.DataFrame]:
    import yfinance as yf

    out: dict[str, pd.DataFrame] = {}
    todo = list(tickers)
    for attempt in range(3):
        if not todo:
            break
        try:
            raw = yf.download(
                todo, start=start.isoformat(), end=(end + timedelta(days=1)).isoformat(),
                auto_adjust=False, actions=False, group_by="ticker",
                threads=True, progress=False,
            )
        except Exception as e:  # noqa: BLE001
            print(f"下载失败（第 {attempt + 1} 次）: {e}", file=sys.stderr)
            time.sleep(10 * (attempt + 1))
            continue
        for t in todo:
            try:
                sub = raw[t] if isinstance(raw.columns, pd.MultiIndex) else raw
                sub = sub[["Open", "Close", "Adj Close"]].dropna(subset=["Close"])
            except KeyError:
                continue
            if len(sub):
                sub.index = pd.to_datetime(sub.index).date
                out[t] = sub
        todo = [t for t in todo if t not in out]
        if todo:
            time.sleep(5 * (attempt + 1))
    return out


def fetch_mock(tickers: list[str], start: date, end: date) -> dict[str, pd.DataFrame]:
    days = sessions(start, end)
    out = {}
    for t in tickers:
        if t.startswith("FAKE"):
            continue  # 模拟：代码有误，拿不到数据
        rng = np.random.default_rng(zlib.crc32(t.encode()))
        vol = 0.012 if t in {b for b, _ in BENCHMARKS} else 0.035
        drift = 0.0004 if t in {b for b, _ in BENCHMARKS} else rng.normal(0, 0.0015)
        r = rng.normal(drift, vol, len(days))
        close = 10 * np.exp(np.cumsum(r))
        gap = rng.normal(0, vol / 3, len(days))
        open_ = np.r_[close[0], close[:-1]] * np.exp(gap)
        out[t] = pd.DataFrame({"Open": open_, "Close": close, "Adj Close": close}, index=days)
    return out


def load_prices(tickers: list[str], start: date, end: date, mock: bool) -> dict[str, pd.DataFrame]:
    """每次都重新下载完整区间（保证复权口径一致）；下载不到的（如已退市）用仓库里的缓存。"""
    fresh = fetch_mock(tickers, start, end) if mock else fetch_yahoo(tickers, start, end)
    out = {}
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    for t in tickers:
        cache = CACHE_DIR / f"{t}.csv"
        if t in fresh:
            out[t] = fresh[t]
            if not mock:
                fresh[t].to_csv(cache, index_label="Date")
        elif cache.exists():
            df = pd.read_csv(cache, index_col="Date")
            df.index = pd.to_datetime(df.index).date
            out[t] = df
            print(f"{t}: 用缓存数据", file=sys.stderr)
    return out


# ---------------------------------------------------------------- 计算
def ratio_series(px: pd.DataFrame | None, buy: date, sell: date, days: list[date]):
    """返回 (逐日 价值/成本 序列, 买入原始开盘价, 最新原始价, 说明)。"""
    if px is None or px.empty:
        return None, None, None, "没有行情数据（代码可能有误或已退市）"
    px = px.sort_index()
    factor = px["Adj Close"] / px["Close"]
    adj_open = px["Open"] * factor
    adj_close = px["Adj Close"]
    if buy not in px.index or pd.isna(adj_open.get(buy)) or adj_open[buy] <= 0:
        return None, None, None, f"{buy} 没有开盘价，无法买入"
    base = adj_open[buy]
    note = ""
    closes = adj_close.reindex(days).ffill()
    vals = []
    for d in days:
        if d == sell:
            v = adj_open.get(sell)
            if v is None or pd.isna(v):
                v = closes[d]
                note = "卖出日没有开盘价，按最后可得价格计"
            vals.append(v / base)
        else:
            vals.append(closes[d] / base)
    last_day = days[-1]
    raw_open = float(px["Open"][buy])
    if last_day == sell and sell in px.index and pd.notna(px["Open"].get(sell)):
        last_raw = float(px["Open"][sell])
    else:
        last_raw = float(px["Close"].reindex(days).ffill()[last_day])
    if px.index.max() < last_day:
        note = f"{px.index.max()} 之后没有新数据（可能停牌或退市），按最后价格计"
    return np.array(vals, dtype=float), raw_open, last_raw, note


def max_drawdown(values: np.ndarray) -> float:
    wealth = 1 + values
    peak = np.maximum.accumulate(wealth)
    return float((wealth / peak - 1).min())


def build(mock: bool, as_of: date | None) -> dict:
    ports, errors = load_portfolios()
    now = datetime.now(timezone.utc)
    # “今天” = 最近一个已经收盘的交易日（--as-of 测试时直接用指定日期）
    today = as_of or last_closed_session(now)
    all_tickers = sorted({h["ticker"] for p in ports for h in p["holdings"]} | {b for b, _ in BENCHMARKS})
    prices = {}
    if ports:
        start = min(p["buy_date"] for p in ports) - timedelta(days=7)
        end = min(today, max(p["sell_date"] for p in ports))
        prices = load_prices(all_tickers, start, end, mock)

    if ports and "SPY" not in prices:
        # 让 GitHub Actions 显示失败（会发邮件提醒），旧看板保持不变
        raise SystemExit("拿不到行情数据（Yahoo Finance 可能临时不可用或 yfinance 需要升级）")
    spy = prices.get("SPY")
    market_days = sorted(d for d in (spy.index if spy is not None else []) if d <= today)
    last_data = market_days[-1] if market_days else None

    out_ports = []
    for p in ports:
        buy, sell = p["buy_date"], p["sell_date"]
        total_sessions = len(sessions(buy, sell))
        base = {
            "id": p["id"], "file": p["file"],
            "signal_date": p["signal_date"].isoformat(),
            "buy_date": buy.isoformat(), "sell_date": sell.isoformat(),
            "n": len(p["holdings"]), "total_sessions": total_sessions,
            "extra_cols": p["extra_cols"],
        }
        if last_data is None or last_data < buy:
            base.update(status="pending", sessions_held=0, dates=[], series={},
                        holdings=[{**h, "ret": None, "contrib": None, "buy_px": None,
                                   "last_px": None, "note": ""} for h in p["holdings"]],
                        ret=None, bench={}, excess={}, mdd=None, warnings=[])
            out_ports.append(base)
            continue
        end_day = min(sell, last_data)
        days = [d for d in market_days if buy <= d <= end_day]
        status = "closed" if end_day == sell else "active"

        port_val = np.zeros(len(days))
        used_w = 0.0
        holdings, warnings = [], []
        for h in p["holdings"]:
            r, buy_px, last_px, note = ratio_series(prices.get(h["ticker"]), buy, sell, days)
            if r is None:
                warnings.append(f"{h['ticker']}: {note}，已剔除并按剩余权重重新分配")
                holdings.append({**h, "ret": None, "contrib": None, "buy_px": None,
                                 "last_px": None, "note": note, "excluded": True})
                continue
            if note:
                warnings.append(f"{h['ticker']}: {note}")
            port_val += h["weight"] * (r - 1)
            used_w += h["weight"]
            holdings.append({**h, "ret": float(r[-1] - 1), "buy_px": buy_px, "last_px": last_px,
                             "note": note, "_r": r})
        if used_w > 0:
            port_val /= used_w
        for h in holdings:
            if h.get("ret") is not None:
                h["weight_used"] = h["weight"] / used_w
                h["contrib"] = h["weight_used"] * h["ret"]
                h.pop("_r", None)

        series = {"portfolio": [round(float(x), 6) for x in port_val]}
        bench, excess = {}, {}
        for b, _ in BENCHMARKS:
            r, *_ = ratio_series(prices.get(b), buy, sell, days)
            if r is not None:
                series[b] = [round(float(x - 1), 6) for x in r]
                bench[b] = float(r[-1] - 1)
                excess[b] = float(port_val[-1] - bench[b])
        base.update(
            status=status, sessions_held=len(days),
            dates=[d.isoformat() for d in days], series=series,
            holdings=holdings, ret=float(port_val[-1]) if len(days) else None,
            bench=bench, excess=excess,
            mdd=max_drawdown(np.r_[0.0, port_val]) if len(days) else None,
            warnings=warnings,
        )
        out_ports.append(base)

    out_ports.sort(key=lambda x: (x["signal_date"], x["id"]), reverse=True)

    # 持有中的股票如果缺最新一天（Yahoo 有时收盘后几小时才补齐个别股票），网页据此再触发更新。
    # 最后一行早于 5 个交易日前的视为退市/停牌，不算。
    lagging = set()
    if last_data is not None:
        recent = market_days[-6] if len(market_days) >= 6 else market_days[0]
        for p in out_ports:
            if p["status"] != "active":
                continue
            for h in p["holdings"]:
                px = prices.get(h["ticker"])
                have = sorted(d for d in px.dropna(subset=["Close"]).index if d <= last_data) if px is not None else []
                if not have or (recent <= have[-1] < last_data):
                    lagging.add(h["ticker"])
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "as_of": last_data.isoformat() if last_data else None,
        "mock": mock,
        "hold_weeks": HOLD_WEEKS,
        "benchmarks": [{"ticker": b, "name": n} for b, n in BENCHMARKS],
        "portfolios": out_ports,
        "errors": errors,
        "lagging": sorted(lagging),
        # 网页用它判断“数据是不是到最近一个收盘日”，不是就自动触发更新
        "closes": [[d.isoformat(), int(c.timestamp() * 1000)]
                   for d, c in session_closes(today - timedelta(days=10), today + timedelta(days=150))],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", action="store_true", help="用模拟行情（离线测试）")
    ap.add_argument("--as-of", help="模拟“今天”的日期 YYYY-MM-DD（测试用）")
    ap.add_argument("--out", default=str(ROOT / "site"))
    args = ap.parse_args()
    as_of = date.fromisoformat(args.as_of) if args.as_of else None

    data = build(args.mock, as_of)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    (out / "data.json").write_text(payload, encoding="utf-8")
    html = TEMPLATE.read_text(encoding="utf-8").replace("/*__DATA__*/null", payload.replace("</", "<\\/"))
    (out / "index.html").write_text(html, encoding="utf-8")
    (out / ".nojekyll").write_text("")
    print(f"完成：{len(data['portfolios'])} 个组合，数据截至 {data['as_of']}")
    for e in data["errors"]:
        print("注意:", e, file=sys.stderr)


if __name__ == "__main__":
    main()
