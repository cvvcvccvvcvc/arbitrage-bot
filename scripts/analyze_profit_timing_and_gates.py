#!/usr/bin/env python3
"""Generate runtime arbitrage analysis charts from normalized CSV/log exports.

The script intentionally lives outside bot runtime code. It consumes analysis
artifacts produced from logs and a deposit-ratio JSONL export, then writes PNG
charts and CSV summaries under tmp_charts/arb_profit_analysis by default.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Iterable

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT_DIR = ROOT / "tmp_charts" / "arb_profit_analysis"
COLORS = {
    "THEBNB": (47, 109, 246),
    "THEETH": (21, 145, 88),
    "THEUSDC": (230, 126, 34),
    "THEUSDT": (214, 64, 69),
    "SUSDC": (132, 83, 193),
    "AVNTUSDC": (110, 110, 110),
}
THE_SYMBOLS = {"THEBNB", "THEETH", "THEUSDC", "THEUSDT"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--trades-csv",
        type=Path,
        default=DEFAULT_OUT_DIR / "all_trades.csv",
        help="Normalized trade CSV with timing and realized PnL columns.",
    )
    parser.add_argument(
        "--gates-csv",
        type=Path,
        default=DEFAULT_OUT_DIR / "all_gates.csv",
        help="Normalized gate-check CSV with signed_discrepancy_vs_spot.",
    )
    parser.add_argument(
        "--dep-ratios-jsonl",
        type=Path,
        default=ROOT / "dep_ratios.jsonl",
        help="Deposit-ratio JSONL export. Invalid shell-copy lines are skipped.",
    )
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--start", default="2026-05-01")
    parser.add_argument("--end", default="2026-08-01")
    return parser.parse_args()


def load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    candidates = [
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf" if bold else "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/Library/Fonts/Arial.ttf",
    ]
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


FONT = load_font(18)
SMALL = load_font(14)
TINY = load_font(12)
TITLE = load_font(28, bold=True)
SUBTITLE = load_font(18, bold=True)


def fnum(value: str | None) -> float | None:
    if value is None or value == "":
        return None
    try:
        out = float(value)
    except ValueError:
        return None
    if math.isnan(out) or math.isinf(out):
        return None
    return out


def parse_bool(value: str | None) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "y"}


def parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1]
    raw = raw.replace("T", " ")
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def read_completed_trades(path: Path) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for row in read_csv(path):
        if row.get("status") != "completed":
            continue
        expected_gap = fnum(row.get("expected_minus_realized_usd"))
        pnl = fnum(row.get("pnl_with_gas_usd"))
        accepted_to_sell = fnum(row.get("accepted_to_sell_sec"))
        transfer_to_sell = fnum(row.get("transfer_to_sell_sec"))
        if expected_gap is None or pnl is None:
            continue
        rows.append(
            {
                "dataset": row.get("dataset", ""),
                "symbol": row.get("symbol", ""),
                "accepted_ts": parse_ts(row.get("accepted_ts")),
                "accepted_to_sell_sec": accepted_to_sell,
                "accepted_to_finish_sec": fnum(row.get("accepted_to_finish_sec")),
                "accepted_to_transfer_sec": fnum(row.get("accepted_to_transfer_sec")),
                "transfer_to_credit_sec": fnum(row.get("transfer_to_credit_sec")),
                "credit_to_sell_sec": fnum(row.get("credit_to_sell_sec")),
                "transfer_to_sell_sec": transfer_to_sell,
                "expected_minus_realized_usd": expected_gap,
                "discrepancy_slippage_pct_points": fnum(row.get("discrepancy_slippage_pct_points")),
                "entry_discrepancy_pct": fnum(row.get("entry_discrepancy_pct")),
                "realized_discrepancy_pct": fnum(row.get("realized_discrepancy_pct")),
                "expected_after_gas_usd": fnum(row.get("expected_after_gas_usd")),
                "pnl_with_gas_usd": pnl,
            }
        )
    return rows


def read_trade_markers(path: Path, start: datetime, end: datetime) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for row in read_csv(path):
        symbol = row.get("symbol", "")
        accepted_ts = parse_ts(row.get("accepted_ts"))
        if symbol not in THE_SYMBOLS or accepted_ts is None:
            continue
        if accepted_ts < start or accepted_ts >= end:
            continue
        rows.append(
            {
                "symbol": symbol,
                "accepted_ts": accepted_ts,
                "status": row.get("status", ""),
                "pnl_with_gas_usd": fnum(row.get("pnl_with_gas_usd")),
                "expected_after_gas_usd": fnum(row.get("expected_after_gas_usd")),
                "entry_discrepancy_pct": fnum(row.get("entry_discrepancy_pct")),
            }
        )
    return rows


def read_gates(path: Path) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for row in read_csv(path):
        signed = fnum(row.get("signed_discrepancy_vs_spot"))
        threshold = fnum(row.get("threshold"))
        ts = parse_ts(row.get("ts"))
        if signed is None or threshold is None or ts is None:
            continue
        rows.append(
            {
                "dataset": row.get("dataset", ""),
                "symbol": row.get("symbol", ""),
                "ts": ts,
                "signed_discrepancy_vs_spot": signed,
                "threshold": threshold,
                "pass": parse_bool(row.get("pass")),
                "accepted": parse_bool(row.get("accepted")),
                "reason": row.get("reason", ""),
            }
        )
    return rows


def read_dep_ratios(path: Path, start: datetime, end: datetime) -> tuple[list[dict[str, object]], int]:
    rows: list[dict[str, object]] = []
    skipped = 0
    with path.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or not line.startswith("{"):
                skipped += 1
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1
                continue
            ts = parse_ts(raw.get("ts"))
            ratio = raw.get("deposit_ratio")
            threshold = raw.get("threshold")
            if ts is None or ratio is None or threshold is None:
                skipped += 1
                continue
            if ts < start or ts >= end:
                continue
            rows.append(
                {
                    "ts": ts,
                    "symbol": raw.get("symbol", ""),
                    "deposit_ratio": float(ratio),
                    "threshold": float(threshold),
                    "capital_target": float(raw.get("capital_target") or 0.0),
                    "vault_deposit_amount": float(raw.get("vault_deposit_amount") or 0.0),
                    "vault_paired_amount": float(raw.get("vault_paired_amount") or 0.0),
                }
            )
    return rows, skipped


def pearson(points: list[tuple[float, float]]) -> float | None:
    if len(points) < 3:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    mx = statistics.mean(xs)
    my = statistics.mean(ys)
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 0 or vy <= 0:
        return None
    return sum((x - mx) * (y - my) for x, y in points) / math.sqrt(vx * vy)


def ranks(values: list[float]) -> list[float]:
    order = sorted(enumerate(values), key=lambda item: item[1])
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i + 1
        while j < len(order) and order[j][1] == order[i][1]:
            j += 1
        rank = (i + 1 + j) / 2.0
        for k in range(i, j):
            out[order[k][0]] = rank
        i = j
    return out


def spearman(points: list[tuple[float, float]]) -> float | None:
    if len(points) < 3:
        return None
    xs = ranks([p[0] for p in points])
    ys = ranks([p[1] for p in points])
    return pearson(list(zip(xs, ys)))


def slope(points: list[tuple[float, float]]) -> float | None:
    if len(points) < 2:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    mx = statistics.mean(xs)
    my = statistics.mean(ys)
    denom = sum((x - mx) ** 2 for x in xs)
    if denom <= 0:
        return None
    return sum((x - mx) * (y - my) for x, y in points) / denom


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    pos = (len(ordered) - 1) * pct
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] * (hi - pos) + ordered[hi] * (pos - lo)


def write_correlation_summary(trades: list[dict[str, object]], out_path: Path) -> None:
    metrics = [
        "accepted_to_sell_sec",
        "accepted_to_finish_sec",
        "accepted_to_transfer_sec",
        "transfer_to_credit_sec",
        "credit_to_sell_sec",
        "transfer_to_sell_sec",
    ]
    scopes = {
        "all": trades,
        "july": [r for r in trades if str(r.get("dataset", "")).startswith("july")],
        "may": [r for r in trades if str(r.get("dataset", "")).startswith("may")],
    }
    symbols = ["ALL"] + sorted({str(r["symbol"]) for r in trades})
    fields = [
        "scope",
        "symbol",
        "metric",
        "target",
        "n",
        "pearson_r",
        "spearman_r",
        "slope_per_sec",
        "avg_time_sec",
        "p95_time_sec",
        "avg_target_value",
    ]
    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for scope, scope_rows in scopes.items():
            for symbol in symbols:
                rows = scope_rows if symbol == "ALL" else [r for r in scope_rows if r["symbol"] == symbol]
                for metric in metrics:
                    for target in ["expected_minus_realized_usd", "discrepancy_slippage_pct_points"]:
                        pairs: list[tuple[float, float]] = []
                        for row in rows:
                            x = row.get(metric)
                            y = row.get(target)
                            if isinstance(x, float) and isinstance(y, float):
                                pairs.append((x, y))
                        if len(pairs) < 3:
                            continue
                        xs = [p[0] for p in pairs]
                        ys = [p[1] for p in pairs]
                        writer.writerow(
                            {
                                "scope": scope,
                                "symbol": symbol,
                                "metric": metric,
                                "target": target,
                                "n": len(pairs),
                                "pearson_r": fmt(pearson(pairs), 4),
                                "spearman_r": fmt(spearman(pairs), 4),
                                "slope_per_sec": fmt(slope(pairs), 6),
                                "avg_time_sec": fmt(statistics.mean(xs), 3),
                                "p95_time_sec": fmt(percentile(xs, 0.95), 3),
                                "avg_target_value": fmt(statistics.mean(ys), 6),
                            }
                        )


def write_dep_ratio_summary(rows: list[dict[str, object]], out_path: Path) -> None:
    groups: dict[tuple[str, str], list[dict[str, object]]] = defaultdict(list)
    for row in rows:
        ts = row["ts"]
        assert isinstance(ts, datetime)
        month = ts.strftime("%Y-%m")
        groups[(month, str(row["symbol"]))].append(row)
    fields = [
        "month",
        "symbol",
        "n",
        "first_ts",
        "last_ts",
        "threshold_latest",
        "capital_target_latest",
        "ratio_min",
        "ratio_p10",
        "ratio_median",
        "ratio_mean",
        "ratio_p90",
        "ratio_max",
        "share_at_or_above_threshold",
        "avg_distance_to_threshold_pct_points",
        "median_distance_to_threshold_pct_points",
    ]
    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for (month, symbol), group in sorted(groups.items()):
            ratios = [float(r["deposit_ratio"]) for r in group]
            distances = [(float(r["deposit_ratio"]) - float(r["threshold"])) * 100 for r in group]
            latest = max(group, key=lambda r: r["ts"])
            writer.writerow(
                {
                    "month": month,
                    "symbol": symbol,
                    "n": len(group),
                    "first_ts": min(r["ts"] for r in group),
                    "last_ts": max(r["ts"] for r in group),
                    "threshold_latest": fmt(float(latest["threshold"]), 4),
                    "capital_target_latest": fmt(float(latest["capital_target"]), 2),
                    "ratio_min": fmt(min(ratios), 5),
                    "ratio_p10": fmt(percentile(ratios, 0.10), 5),
                    "ratio_median": fmt(statistics.median(ratios), 5),
                    "ratio_mean": fmt(statistics.mean(ratios), 5),
                    "ratio_p90": fmt(percentile(ratios, 0.90), 5),
                    "ratio_max": fmt(max(ratios), 5),
                    "share_at_or_above_threshold": fmt(
                        sum(float(r["deposit_ratio"]) >= float(r["threshold"]) for r in group) / len(group), 4
                    ),
                    "avg_distance_to_threshold_pct_points": fmt(statistics.mean(distances), 3),
                    "median_distance_to_threshold_pct_points": fmt(statistics.median(distances), 3),
                }
            )


def fmt(value: float | None, digits: int = 2) -> str:
    if value is None:
        return ""
    return f"{value:.{digits}f}"


def expanded_range(values: list[float], pad: float = 0.08, include_zero: bool = False) -> tuple[float, float]:
    finite = [v for v in values if math.isfinite(v)]
    if not finite:
        return 0.0, 1.0
    lo = min(finite)
    hi = max(finite)
    if include_zero:
        lo = min(lo, 0.0)
        hi = max(hi, 0.0)
    if lo == hi:
        delta = abs(lo) * 0.1 or 1.0
        return lo - delta, hi + delta
    delta = (hi - lo) * pad
    return lo - delta, hi + delta


def draw_text(draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, font: ImageFont.ImageFont, fill=(35, 35, 35)) -> None:
    draw.text(xy, text, font=font, fill=fill)


def draw_panel_axes(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    x_range: tuple[float, float],
    y_range: tuple[float, float],
    x_label: str,
    y_label: str,
    draw_x_ticks: bool = True,
) -> tuple:
    x0, y0, x1, y1 = box
    draw.rectangle(box, outline=(210, 210, 210), width=1)
    for i in range(6):
        x = x0 + (x1 - x0) * i / 5
        val = x_range[0] + (x_range[1] - x_range[0]) * i / 5
        draw.line((x, y1, x, y1 + 5), fill=(120, 120, 120))
        if draw_x_ticks:
            label = f"{val:.0f}"
            tw = draw.textbbox((0, 0), label, font=TINY)[2]
            draw.text((x - tw / 2, y1 + 8), label, font=TINY, fill=(80, 80, 80))
    for i in range(6):
        y = y1 - (y1 - y0) * i / 5
        val = y_range[0] + (y_range[1] - y_range[0]) * i / 5
        draw.line((x0 - 5, y, x0, y), fill=(120, 120, 120))
        label = f"{val:.1f}"
        tw = draw.textbbox((0, 0), label, font=TINY)[2]
        draw.text((x0 - tw - 8, y - 7), label, font=TINY, fill=(80, 80, 80))
        draw.line((x0, y, x1, y), fill=(238, 238, 238))
    if y_range[0] < 0 < y_range[1]:
        y = map_y(0, y_range, y0, y1)
        draw.line((x0, y, x1, y), fill=(100, 100, 100), width=2)
    if x_label:
        draw.text(((x0 + x1) / 2 - 55, y1 + 35), x_label, font=SMALL, fill=(65, 65, 65))
    draw.text((x0 - 78, y0 - 25), y_label, font=SMALL, fill=(65, 65, 65))
    return x0, y0, x1, y1


def map_x(value: float, x_range: tuple[float, float], x0: int, x1: int) -> float:
    return x0 + (value - x_range[0]) / (x_range[1] - x_range[0]) * (x1 - x0)


def map_y(value: float, y_range: tuple[float, float], y0: int, y1: int) -> float:
    return y1 - (value - y_range[0]) / (y_range[1] - y_range[0]) * (y1 - y0)


def draw_timing_scatter(
    rows: list[dict[str, object]],
    out_path: Path,
    title: str,
    y_key: str,
    y_label: str,
) -> None:
    metrics = [
        ("accepted_to_sell_sec", "accepted -> sell, sec"),
        ("transfer_to_sell_sec", "transfer -> sell, sec"),
    ]
    image = Image.new("RGB", (1450, 780), "white")
    draw = ImageDraw.Draw(image)
    draw_text(draw, (40, 28), title, TITLE)
    draw_text(draw, (40, 62), "Positive Y means realized result was worse than expected at entry.", SMALL, (80, 80, 80))

    y_values = [float(r[y_key]) for r in rows if isinstance(r.get(y_key), float)]
    y_range = expanded_range(y_values, include_zero=True)
    boxes = [(95, 125, 655, 650), (770, 125, 1330, 650)]
    for box, (metric, x_label) in zip(boxes, metrics):
        points = [(float(r[metric]), float(r[y_key]), str(r["symbol"])) for r in rows if isinstance(r.get(metric), float) and isinstance(r.get(y_key), float)]
        x_range = expanded_range([p[0] for p in points])
        draw_panel_axes(draw, box, x_range, y_range, x_label, y_label)
        x0, y0, x1, y1 = box
        for x, y, symbol in points:
            px = map_x(x, x_range, x0, x1)
            py = map_y(y, y_range, y0, y1)
            color = COLORS.get(symbol, (90, 90, 90))
            draw.ellipse((px - 4, py - 4, px + 4, py + 4), fill=color, outline=(255, 255, 255))
        pairs = [(p[0], p[1]) for p in points]
        r = pearson(pairs)
        sp = spearman(pairs)
        sl = slope(pairs)
        if sl is not None and pairs:
            mx = statistics.mean([p[0] for p in pairs])
            my = statistics.mean([p[1] for p in pairs])
            xa, xb = x_range
            ya = my + sl * (xa - mx)
            yb = my + sl * (xb - mx)
            draw.line(
                (map_x(xa, x_range, x0, x1), map_y(ya, y_range, y0, y1), map_x(xb, x_range, x0, x1), map_y(yb, y_range, y0, y1)),
                fill=(35, 35, 35),
                width=2,
            )
        draw_text(draw, (x0 + 12, y0 + 10), f"n={len(points)}  pearson={fmt(r, 3)}  spearman={fmt(sp, 3)}", SMALL)
        draw_text(draw, (x0 + 12, y0 + 34), f"slope={fmt(sl, 4)} per sec", SMALL, (80, 80, 80))

    legend_x = 1110
    legend_y = 25
    for i, symbol in enumerate(sorted({str(r["symbol"]) for r in rows})):
        y = legend_y + i * 24
        draw.rectangle((legend_x, y + 4, legend_x + 14, y + 18), fill=COLORS.get(symbol, (80, 80, 80)))
        draw.text((legend_x + 22, y), symbol, font=SMALL, fill=(50, 50, 50))
    image.save(out_path)


def draw_gate_histograms(rows: list[dict[str, object]], out_path: Path, title: str) -> None:
    by_symbol: dict[str, list[dict[str, object]]] = defaultdict(list)
    for row in rows:
        by_symbol[str(row["symbol"])].append(row)
    symbols = sorted(by_symbol)
    if not symbols:
        return
    image = Image.new("RGB", (1450, 980), "white")
    draw = ImageDraw.Draw(image)
    draw_text(draw, (40, 28), title, TITLE)
    draw_text(draw, (40, 62), "Histogram of signed_discrepancy_vs_spot; vertical line is that bot's gate threshold.", SMALL, (80, 80, 80))
    cols = 2
    panel_w = 620
    panel_h = 360
    x_start = 95
    y_start = 125
    gap_x = 95
    gap_y = 85
    values_all = [float(r["signed_discrepancy_vs_spot"]) for r in rows]
    x_range = expanded_range(values_all)
    x_range = (min(x_range[0], -1.5), max(x_range[1], 0.6))
    bins = 42
    for idx, symbol in enumerate(symbols):
        col = idx % cols
        row_i = idx // cols
        x0 = x_start + col * (panel_w + gap_x)
        y0 = y_start + row_i * (panel_h + gap_y)
        x1 = x0 + panel_w
        y1 = y0 + panel_h
        panel_rows = by_symbol[symbol]
        values = [float(r["signed_discrepancy_vs_spot"]) for r in panel_rows]
        threshold = statistics.median([float(r["threshold"]) for r in panel_rows])
        counts = [0] * bins
        for value in values:
            idx_bin = int((value - x_range[0]) / (x_range[1] - x_range[0]) * bins)
            idx_bin = min(max(idx_bin, 0), bins - 1)
            counts[idx_bin] += 1
        max_count = max(counts) if counts else 1
        draw.rectangle((x0, y0, x1, y1), outline=(215, 215, 215))
        for i, count in enumerate(counts):
            bx0 = x0 + i * panel_w / bins
            bx1 = x0 + (i + 1) * panel_w / bins - 1
            bh = 0 if max_count == 0 else count / max_count * (panel_h - 58)
            draw.rectangle((bx0, y1 - bh - 30, bx1, y1 - 30), fill=COLORS.get(symbol, (120, 120, 120)))
        tx = map_x(threshold, x_range, x0, x1)
        draw.line((tx, y0 + 10, tx, y1 - 25), fill=(30, 30, 30), width=2)
        for tick in [-1.5, -1.0, -0.5, 0.0, 0.5]:
            if x_range[0] <= tick <= x_range[1]:
                px = map_x(tick, x_range, x0, x1)
                draw.line((px, y1 - 28, px, y1 - 22), fill=(90, 90, 90))
                label = f"{tick:.1f}%"
                tw = draw.textbbox((0, 0), label, font=TINY)[2]
                draw.text((px - tw / 2, y1 - 18), label, font=TINY, fill=(80, 80, 80))
        pass_share = sum(bool(r["pass"]) for r in panel_rows) / len(panel_rows)
        accepted_share = sum(bool(r["accepted"]) for r in panel_rows) / len(panel_rows)
        draw_text(draw, (x0 + 10, y0 + 8), symbol, SUBTITLE)
        draw_text(draw, (x0 + 10, y0 + 36), f"n={len(panel_rows)}  pass={pass_share:.1%}  accepted={accepted_share:.1%}  threshold={threshold:.2f}%", SMALL)
    image.save(out_path)


def draw_dep_ratio_distance(rows: list[dict[str, object]], out_path: Path, skipped: int) -> None:
    if not rows:
        return
    image = Image.new("RGB", (1500, 820), "white")
    draw = ImageDraw.Draw(image)
    draw_text(draw, (40, 28), "Deposit ratio distance to threshold", TITLE)
    draw_text(draw, (40, 62), "Y = (deposit_ratio - threshold) in percentage points. 0 means exactly at configured upper boundary.", SMALL, (80, 80, 80))
    if skipped:
        draw_text(draw, (40, 86), f"Skipped invalid copy/prompt lines: {skipped}", TINY, (110, 110, 110))
    x0, y0, x1, y1 = 95, 130, 1320, 700
    ts_values = [r["ts"].timestamp() for r in rows if isinstance(r["ts"], datetime)]
    x_range = expanded_range(ts_values, pad=0.02)
    distances = [(float(r["deposit_ratio"]) - float(r["threshold"])) * 100 for r in rows]
    y_range = expanded_range(distances, include_zero=True)
    draw_panel_axes(draw, (x0, y0, x1, y1), x_range, y_range, "date", "ratio-threshold, pp", draw_x_ticks=False)
    if y_range[0] < 0 < y_range[1]:
        zy = map_y(0.0, y_range, y0, y1)
        draw.line((x0, zy, x1, zy), fill=(20, 20, 20), width=2)
    by_symbol: dict[str, list[dict[str, object]]] = defaultdict(list)
    for row in rows:
        by_symbol[str(row["symbol"])].append(row)
    for symbol, group in sorted(by_symbol.items()):
        group = sorted(group, key=lambda r: r["ts"])
        points = []
        for r in group:
            ts = r["ts"]
            assert isinstance(ts, datetime)
            distance = (float(r["deposit_ratio"]) - float(r["threshold"])) * 100
            points.append((map_x(ts.timestamp(), x_range, x0, x1), map_y(distance, y_range, y0, y1)))
        if len(points) >= 2:
            draw.line(points, fill=COLORS.get(symbol, (80, 80, 80)), width=2)
        for px, py in points[:: max(1, len(points) // 120)]:
            draw.ellipse((px - 2, py - 2, px + 2, py + 2), fill=COLORS.get(symbol, (80, 80, 80)))
    # Date labels override numeric labels with readable ticks.
    draw.rectangle((x0 - 3, y1 + 8, x1 + 3, y1 + 35), fill="white")
    t0, t1 = x_range
    for i in range(7):
        t = t0 + (t1 - t0) * i / 6
        x = x0 + (x1 - x0) * i / 6
        label = datetime.fromtimestamp(t).strftime("%m-%d")
        tw = draw.textbbox((0, 0), label, font=TINY)[2]
        draw.text((x - tw / 2, y1 + 10), label, font=TINY, fill=(80, 80, 80))
    legend_x = 1350
    legend_y = 140
    for i, symbol in enumerate(sorted(by_symbol)):
        y = legend_y + i * 28
        draw.rectangle((legend_x, y + 4, legend_x + 16, y + 20), fill=COLORS.get(symbol, (80, 80, 80)))
        draw.text((legend_x + 24, y), symbol, font=SMALL, fill=(50, 50, 50))
    image.save(out_path)


def draw_dep_ratio_monthly_bars(rows: list[dict[str, object]], out_path: Path) -> None:
    groups: dict[tuple[str, str], list[float]] = defaultdict(list)
    for row in rows:
        ts = row["ts"]
        assert isinstance(ts, datetime)
        key = (ts.strftime("%Y-%m"), str(row["symbol"]))
        groups[key].append((float(row["deposit_ratio"]) - float(row["threshold"])) * 100)
    symbols = sorted({symbol for _, symbol in groups})
    months = sorted({month for month, _ in groups})
    image = Image.new("RGB", (1450, 760), "white")
    draw = ImageDraw.Draw(image)
    draw_text(draw, (40, 28), "Median distance to deposit-ratio threshold by month", TITLE)
    draw_text(draw, (40, 62), "Negative values mean the pool usually had room below its configured stop threshold.", SMALL, (80, 80, 80))
    x0, y0, x1, y1 = 95, 130, 1340, 650
    medians = [statistics.median(vals) for vals in groups.values()]
    y_range = expanded_range(medians, include_zero=True)
    draw_panel_axes(
        draw,
        (x0, y0, x1, y1),
        (0, max(1, len(months) * len(symbols))),
        y_range,
        "month / symbol",
        "median pp",
        draw_x_ticks=False,
    )
    total_slots = max(1, len(months) * len(symbols))
    slot_w = (x1 - x0) / total_slots
    for m_idx, month in enumerate(months):
        for s_idx, symbol in enumerate(symbols):
            vals = groups.get((month, symbol))
            if not vals:
                continue
            slot = m_idx * len(symbols) + s_idx
            center = x0 + (slot + 0.5) * slot_w
            value = statistics.median(vals)
            y = map_y(value, y_range, y0, y1)
            zy = map_y(0.0, y_range, y0, y1)
            draw.rectangle((center - slot_w * 0.35, min(y, zy), center + slot_w * 0.35, max(y, zy)), fill=COLORS.get(symbol, (100, 100, 100)))
            label = symbol.replace("THE", "T")
            tw = draw.textbbox((0, 0), label, font=TINY)[2]
            draw.text((center - tw / 2, y1 + 8), label, font=TINY, fill=(70, 70, 70))
        month_center = x0 + (m_idx * len(symbols) + len(symbols) / 2) * slot_w
        tw = draw.textbbox((0, 0), month, font=SMALL)[2]
        draw.text((month_center - tw / 2, y1 + 35), month, font=SMALL, fill=(50, 50, 50))
    image.save(out_path)


def nearest_dep_ratio_at_trade(dep_rows: list[dict[str, object]], ts: datetime) -> float | None:
    best_ratio: float | None = None
    best_delta: float | None = None
    for row in dep_rows:
        row_ts = row["ts"]
        assert isinstance(row_ts, datetime)
        delta = abs((row_ts - ts).total_seconds())
        if best_delta is None or delta < best_delta:
            best_delta = delta
            best_ratio = float(row["deposit_ratio"])
    return best_ratio


def draw_dep_ratio_per_symbol_with_trades(
    dep_rows: list[dict[str, object]],
    trade_rows: list[dict[str, object]],
    out_dir: Path,
) -> None:
    by_symbol: dict[str, list[dict[str, object]]] = defaultdict(list)
    trades_by_symbol: dict[str, list[dict[str, object]]] = defaultdict(list)
    for row in dep_rows:
        symbol = str(row["symbol"])
        if symbol in THE_SYMBOLS:
            by_symbol[symbol].append(row)
    for row in trade_rows:
        symbol = str(row["symbol"])
        if symbol in THE_SYMBOLS:
            trades_by_symbol[symbol].append(row)

    for symbol in sorted(THE_SYMBOLS):
        rows = sorted(by_symbol.get(symbol, []), key=lambda r: r["ts"])
        if not rows:
            continue
        trades = sorted(trades_by_symbol.get(symbol, []), key=lambda r: r["accepted_ts"])
        image = Image.new("RGB", (1350, 720), "white")
        draw = ImageDraw.Draw(image)
        draw_text(draw, (40, 28), f"{symbol} deposit ratio with trades", TITLE)
        draw_text(
            draw,
            (40, 62),
            "Green = profitable completed trade, red = losing completed trade, orange square = failed/other accepted trade.",
            SMALL,
            (80, 80, 80),
        )
        x0, y0, x1, y1 = 95, 125, 1190, 610
        ts_values = [r["ts"].timestamp() for r in rows if isinstance(r["ts"], datetime)]
        ratios = [float(r["deposit_ratio"]) for r in rows]
        thresholds = [float(r["threshold"]) for r in rows]
        x_range = expanded_range(ts_values, pad=0.02)
        y_range = expanded_range(ratios + thresholds, pad=0.08)
        y_range = (max(0.0, y_range[0]), min(1.02, y_range[1]))
        draw_panel_axes(
            draw,
            (x0, y0, x1, y1),
            x_range,
            y_range,
            "date",
            "deposit ratio",
            draw_x_ticks=False,
        )

        points = []
        for row in rows:
            ts = row["ts"]
            assert isinstance(ts, datetime)
            points.append((map_x(ts.timestamp(), x_range, x0, x1), map_y(float(row["deposit_ratio"]), y_range, y0, y1)))
        if len(points) >= 2:
            draw.line(points, fill=COLORS.get(symbol, (80, 80, 80)), width=2)
        step = max(1, len(points) // 180)
        for px, py in points[::step]:
            draw.ellipse((px - 2, py - 2, px + 2, py + 2), fill=COLORS.get(symbol, (80, 80, 80)))

        threshold = thresholds[-1]
        threshold_y = map_y(threshold, y_range, y0, y1)
        draw.line((x0, threshold_y, x1, threshold_y), fill=(20, 20, 20), width=2)
        draw_text(draw, (x1 - 120, threshold_y - 24), f"threshold {threshold:.2f}", SMALL, (35, 35, 35))

        for trade in trades:
            ts = trade["accepted_ts"]
            assert isinstance(ts, datetime)
            ratio = nearest_dep_ratio_at_trade(rows, ts)
            if ratio is None:
                continue
            px = map_x(ts.timestamp(), x_range, x0, x1)
            py = map_y(ratio, y_range, y0, y1)
            status = str(trade["status"])
            pnl = trade.get("pnl_with_gas_usd")
            if status == "completed" and isinstance(pnl, float):
                fill = (21, 145, 88) if pnl >= 0 else (214, 64, 69)
                draw.ellipse((px - 7, py - 7, px + 7, py + 7), fill=fill, outline=(255, 255, 255), width=2)
            else:
                fill = (230, 126, 34)
                draw.rectangle((px - 7, py - 7, px + 7, py + 7), fill=fill, outline=(255, 255, 255), width=2)
            draw.line((px, y0, px, y1), fill=(225, 225, 225), width=1)

        draw.rectangle((x0 - 3, y1 + 8, x1 + 3, y1 + 36), fill="white")
        t0, t1 = x_range
        for i in range(7):
            t = t0 + (t1 - t0) * i / 6
            x = x0 + (x1 - x0) * i / 6
            label = datetime.fromtimestamp(t).strftime("%m-%d")
            tw = draw.textbbox((0, 0), label, font=TINY)[2]
            draw.text((x - tw / 2, y1 + 10), label, font=TINY, fill=(80, 80, 80))

        completed = [t for t in trades if t["status"] == "completed"]
        wins = sum(1 for t in completed if isinstance(t.get("pnl_with_gas_usd"), float) and float(t["pnl_with_gas_usd"]) >= 0)
        losses = sum(1 for t in completed if isinstance(t.get("pnl_with_gas_usd"), float) and float(t["pnl_with_gas_usd"]) < 0)
        failed = len(trades) - len(completed)
        ratio_values = [float(r["deposit_ratio"]) for r in rows]
        draw_text(draw, (1220, 140), f"points: {len(rows)}", SMALL)
        draw_text(draw, (1220, 168), f"trades: {len(trades)}", SMALL)
        draw_text(draw, (1220, 196), f"wins/losses: {wins}/{losses}", SMALL)
        draw_text(draw, (1220, 224), f"failed/other: {failed}", SMALL)
        draw_text(draw, (1220, 264), f"median ratio: {statistics.median(ratio_values):.4f}", SMALL)
        draw_text(draw, (1220, 292), f"p90 ratio: {percentile(ratio_values, 0.90):.4f}", SMALL)
        draw_text(draw, (1220, 320), f"above threshold: {sum(r >= threshold for r in ratio_values) / len(ratio_values):.1%}", SMALL)

        image.save(out_dir / f"dep_ratio_{symbol.lower()}_with_trades.png")


def main() -> None:
    args = parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)

    trades = read_completed_trades(args.trades_csv)
    gates = read_gates(args.gates_csv)
    start = datetime.fromisoformat(args.start)
    end = datetime.fromisoformat(args.end)
    dep_rows, dep_skipped = read_dep_ratios(args.dep_ratios_jsonl, start, end)
    dep_rows = [r for r in dep_rows if str(r["symbol"]) in THE_SYMBOLS]
    trade_markers = read_trade_markers(args.trades_csv, start, end)
    if dep_rows:
        dep_start = min(r["ts"] for r in dep_rows)
        dep_end = max(r["ts"] for r in dep_rows)
        trade_markers = [
            r
            for r in trade_markers
            if isinstance(r.get("accepted_ts"), datetime)
            and dep_start <= r["accepted_ts"] <= dep_end
        ]

    write_correlation_summary(trades, args.out_dir / "timing_gap_correlation_summary.csv")
    write_dep_ratio_summary(dep_rows, args.out_dir / "dep_ratio_may_jul_summary.csv")

    july_trades = [r for r in trades if str(r.get("dataset", "")).startswith("july")]
    july_gates = [r for r in gates if str(r.get("dataset", "")).startswith("july")]

    draw_timing_scatter(
        july_trades,
        args.out_dir / "timing_vs_expected_gap_july.png",
        "Trade speed vs expected-realized gap, July logs",
        "expected_minus_realized_usd",
        "expected-realized, USD",
    )
    draw_timing_scatter(
        trades,
        args.out_dir / "timing_vs_expected_gap_all.png",
        "Trade speed vs expected-realized gap, all normalized logs",
        "expected_minus_realized_usd",
        "expected-realized, USD",
    )
    draw_timing_scatter(
        july_trades,
        args.out_dir / "timing_vs_slippage_july.png",
        "Trade speed vs discrepancy slippage, July logs",
        "discrepancy_slippage_pct_points",
        "entry-realized, pp",
    )
    draw_gate_histograms(
        july_gates,
        args.out_dir / "signed_gate_histograms_july.png",
        "Signed entry gate distribution, July logs",
    )
    draw_dep_ratio_distance(dep_rows, args.out_dir / "dep_ratio_distance_may_jul.png", dep_skipped)
    draw_dep_ratio_monthly_bars(dep_rows, args.out_dir / "dep_ratio_monthly_distance_may_jul.png")
    draw_dep_ratio_per_symbol_with_trades(dep_rows, trade_markers, args.out_dir)

    print(f"completed_trades={len(trades)} july_completed_trades={len(july_trades)}")
    print(f"gate_checks={len(gates)} july_gate_checks={len(july_gates)}")
    print(f"trade_markers={len(trade_markers)}")
    print(f"dep_ratio_rows={len(dep_rows)} skipped_invalid_dep_ratio_lines={dep_skipped}")
    print(f"out_dir={args.out_dir}")


if __name__ == "__main__":
    main()
