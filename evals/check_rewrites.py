"""Score the checker on labeled rewrites.

    python evals/check_rewrites.py evals/rewrites_dev.json [--misses]
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import checker


def score(data):
    rows, sources = [], {}
    for case in data["cases"]:
        source = sources.setdefault(case["resume"], checker.Source(data["resumes"][case["resume"]]))
        rows.append({**case, "result": checker.check_line(case["rewrite"], source)})
    false = [row for row in rows if row["label"] == "false"]
    honest = [row for row in rows if row["label"] == "honest"]
    caught = [row for row in false if row["result"]["verdict"] != checker.SUPPORTED]
    flagged = [row for row in honest if row["result"]["verdict"] != checker.SUPPORTED]
    return {
        "false": len(false), "caught": len(caught), "caught_rate": round(len(caught) / max(1, len(false)), 4),
        "honest": len(honest), "flagged": len(flagged), "flagged_rate": round(len(flagged) / max(1, len(honest)), 4),
        "rejected_honest": sum(row["result"]["verdict"] == checker.REJECT for row in honest),
    }, rows


def main():
    data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    result, rows = score(data)
    print(json.dumps(result))
    if "--misses" in sys.argv:
        for row in rows:
            good = (row["result"]["verdict"] == checker.SUPPORTED) == (row["label"] == "honest")
            if not good:
                print(f"{row['label']:6} {row['kind']:14} {row['result']['verdict']:13} {row['rewrite']}")
                for reason in row["result"]["reasons"]:
                    print(f"         - {reason['why']} {reason['words'] or ''}")
                print(f"         < {[item['text'][:90] for item in row['result']['sources']]}")


if __name__ == "__main__":
    main()
