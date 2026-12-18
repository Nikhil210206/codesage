"""Evaluate retrieval strategies on CodeSage's own source.

Strategies: embeddings only vs hybrid (embeddings + BM25 keywords), each as Baseline (top 5) or Graph (+ callers/callees).

Metrics per mode:
  hit rate           - any gold chunk appears among the retrieved chunks
  gold recall        - fraction of gold chunks retrieved
  citation precision - verified citations / total citations in the answer
  latency            - seconds per question (retrieval + answer)

Usage:  python eval/run_eval.py [--no-answer]
--no-answer skips the Groq answer call: retrieval metrics only, no API key needed (embeddings are local).
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import statistics
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from codesage import config  # noqa: E402
from codesage.answer import ModelError, answer_question  # noqa: E402
from codesage.graph import build_graph  # noqa: E402
from codesage.index import build_or_load  # noqa: E402
from codesage.ingest import safe_extract  # noqa: E402
from codesage.parser import parse_repo  # noqa: E402
from codesage.retrieve import retrieve  # noqa: E402


def zip_own_source() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for p in sorted((ROOT / "codesage").glob("*.py")):
            z.write(p, f"repo/codesage/{p.name}")  # ingest strips the outer "repo/" like a GitHub zip wrapper
    return buf.getvalue()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-answer", action="store_true")
    args = ap.parse_args()

    if not args.no_answer and not config.api_key():
        sys.exit("GROQ_API_KEY is not set. Add it to .env, or run with --no-answer for retrieval-only metrics.")

    questions = json.loads((ROOT / "eval" / "questions.json").read_text(encoding="utf-8"))
    res = safe_extract(zip_own_source())
    chunks, _ = parse_repo(res.src_dir, res.files)
    graph = build_graph(chunks)
    index = build_or_load(Path(res.src_dir).parent, chunks)
    print(f"Indexed {len(res.files)} files, {len(chunks)} chunks, {graph.number_of_edges()} edges\n")

    # (label, retrieval mode, hybrid search on?)
    configs = [("baseline", "baseline", False), ("graph", "graph", False),
               ("hybrid", "baseline", True), ("hybrid+graph", "graph", True)]
    rows = []
    for label, mode, hybrid in configs:
        index.hybrid = hybrid
        for item in questions:
            t0 = time.perf_counter()
            retrieved = retrieve(index, graph, item["q"], mode)
            got = {r.chunk.id for r in retrieved}
            gold = set(item["gold"])
            cites, err = [], ""
            if not args.no_answer:
                for attempt in range(3):  # ride out Groq rate limits instead of crashing the run
                    try:
                        cites = answer_question(item["q"], retrieved)["citations"]
                        err = ""
                        break
                    except ModelError as e:
                        err = str(e)
                        if e.status != 429:
                            break
                        time.sleep(20 * (attempt + 1))
            dt = time.perf_counter() - t0
            rows.append({
                "mode": label, "question": item["q"],
                "hit": int(bool(got & gold)), "recall": round(len(got & gold) / len(gold), 3),
                "retrieved": len(got),
                "citations": len(cites), "verified": sum(c["verified"] for c in cites),
                "latency_s": round(dt, 2), "error": err,
            })
            print(f"[{label:12}] hit={rows[-1]['hit']} recall={rows[-1]['recall']:.2f}  {item['q'][:60]}")

    out = ROOT / "eval" / "results.csv"
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    failed = [x for x in rows if x["error"]]
    if failed:
        print(f"\n{len(failed)} answer call(s) failed, e.g.: {failed[0]['error']}")
    print("\n| mode | hit rate | gold recall | avg chunks | citation precision | avg latency (s) |")
    print("|---|---|---|---|---|---|")
    for label, _, _ in configs:
        r = [x for x in rows if x["mode"] == label]
        n_c = sum(x["citations"] for x in r)
        prec = f"{sum(x['verified'] for x in r) / n_c:.2f}" if n_c else "n/a"
        print(f"| {label} | {statistics.mean(x['hit'] for x in r):.2f} | {statistics.mean(x['recall'] for x in r):.2f} "
              f"| {statistics.mean(x['retrieved'] for x in r):.1f} | {prec} | {statistics.mean(x['latency_s'] for x in r):.2f} |")
    print(f"\nWrote {out}")


if __name__ == "__main__":
    main()
