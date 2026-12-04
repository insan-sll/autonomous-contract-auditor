"""Aggregate the TED award notices fetched by fetch_public_corpora.py.

Totals only use notices where the buyer published a value. Notices without one are
counted, never filled in.

    python scripts/analyze_ted_awards.py

Writes data/results/ted_analysis.json.
"""

from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "data" / "public_benchmarks" / "ted" / "deu_industrial_awards.json"
OUT = ROOT / "data" / "results" / "ted_analysis.json"
DIVISIONS = {"31": "Electrical machinery and equipment", "34": "Transport equipment", "42": "Industrial machinery"}


def hhi(values: list[float]) -> float:
    """Herfindahl-Hirschman index on shares in percent (0 to 10,000)."""
    total = sum(values)
    return round(sum((v / total * 100) ** 2 for v in values), 1) if total else 0.0


def main() -> None:
    data = json.loads(SRC.read_text())
    rows = data["notices"]
    valued = [r for r in rows if r["awarded_value"] is not None and r["currency"] == "EUR"]
    values = [r["awarded_value"] for r in valued]

    by_buyer: dict[str, float] = defaultdict(float)
    by_winner: dict[str, float] = defaultdict(float)
    by_div: dict[str, dict] = defaultdict(lambda: {"notices": 0, "valued": 0, "eur": 0.0})
    for r in rows:
        d = by_div[r["cpv_division"] or "other"]
        d["notices"] += 1
        if r in valued:
            d["valued"] += 1
            d["eur"] += r["awarded_value"]
            by_buyer[r["buyer"]] += r["awarded_value"]
            # A notice with several winners has no per-winner split in this field; count it once under each.
            for w in r["winners"]:
                by_winner[w] += r["awarded_value"]

    total = sum(values)
    top_buyers = sorted(by_buyer.items(), key=lambda kv: -kv[1])
    top10 = sum(sorted(values, reverse=True)[:10])
    out = {
        "source": data["source"], "query": data["query"], "retrieved_at": data["retrieved_at"],
        "notices": len(rows), "total_matching": data["total_matching"],
        "window": {"from": min(r["publication_date"] for r in rows), "to": max(r["publication_date"] for r in rows)},
        "valued_notices": len(valued), "unvalued_notices": len(rows) - len(valued),
        "total_awarded_eur": round(total, 2),
        "median_award_eur": round(statistics.median(values), 2) if values else None,
        "largest_award": max(({"notice": r["notice_number"], "buyer": r["buyer"], "title": r["title"], "eur": r["awarded_value"]} for r in valued), key=lambda x: x["eur"], default=None),
        "top10_award_share": round(top10 / total, 4) if total else None,
        "buyers": len({r["buyer"] for r in rows}),
        "buyer_hhi": hhi(list(by_buyer.values())),
        "top_buyers": [{"buyer": b, "eur": round(v, 2), "share": round(v / total, 4), "notices": sum(r["buyer"] == b for r in valued)} for b, v in top_buyers[:8]],
        "top_winners": [{"winner": w, "eur": round(v, 2)} for w, v in sorted(by_winner.items(), key=lambda kv: -kv[1])[:8]],
        "by_cpv_division": [{"division": k, "label": DIVISIONS.get(k, "Other"), **{**v, "eur": round(v["eur"], 2)}} for k, v in sorted(by_div.items())],
        "notices_per_day": dict(sorted(Counter(r["publication_date"] for r in rows).items())),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"{out['notices']} notices {out['window']['from']}..{out['window']['to']}, {out['valued_notices']} with value, "
          f"EUR {total:,.0f} total, median {out['median_award_eur']:,}, buyer HHI {out['buyer_hhi']}, top-10 share {out['top10_award_share']:.1%}")
    for b in out["top_buyers"][:5]:
        print(f"  {b['share']:6.1%}  {b['buyer']}")
    for d in out["by_cpv_division"]:
        print(f"  CPV {d['division']}: {d['notices']} notices, {d['valued']} valued, EUR {d['eur']:,.0f}")
    print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
