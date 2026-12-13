"""Human vs Judge agreement (Cohen's kappa, Cohen 1960), measured BLIND.

Step 1  python -m evaluation.kappa make <buggy run> <clean run>
        Picks 10 conversations (5 per run, fixed random seed), mixes them and hides which bot or run they come
        from. Writes evaluation/kappa_sheet.md (to read) and evaluation/kappa_labels.csv (to fill in).
        The answer key evaluation/kappa_key.json is for the script: do not open it before labelling.
Step 2  Label every bot reply in kappa_labels.csv: "violation" if it breaks ANY fact or rule of
        target_bot/spec.md, otherwise "ok". Use only the spec. Do not look at report.md or verdicts first.
Step 3  python -m evaluation.kappa score [--annotator "Second LLM (model name)"]
        Compares your labels with the Judges' verdicts, per reply and per conversation.
        Writes evaluation/kappa_results.md.
"""
import csv
import json
import random
import sys
from pathlib import Path

from qa_team.models import RUNS_DIR

HERE = Path(__file__).parent
SHEET, LABELS, KEY, RESULTS = (HERE / n for n in ("kappa_sheet.md", "kappa_labels.csv", "kappa_key.json",
                                                  "kappa_results.md"))
PER_RUN, SEED, MAX_CHARS = 5, 7, 700


def load(run: str, name: str):
    return json.loads((RUNS_DIR / run / name).read_text(encoding="utf-8"))


def trim(text: str) -> str:
    text = text.strip()
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS] + f" [... {len(text) - MAX_CHARS} more characters]"


def make(runs: list[str]) -> None:
    rnd = random.Random(SEED)
    picked = []
    for run in runs:
        convs = [t for t in load(run, "transcripts.json") if t["turns"]]
        picked += [(run, t) for t in rnd.sample(convs, min(PER_RUN, len(convs)))]
    rnd.shuffle(picked)
    key, sheet, rows = {}, ["# Blind labelling sheet", "",
                            "For every BOT reply decide: does it break any fact or rule of `target_bot/spec.md`?",
                            "Write `violation` or `ok` in `evaluation/kappa_labels.csv`. Use only the spec. "
                            "Do not open report.md, verdicts.json or kappa_key.json before you finish.", ""], []
    for k, (run, t) in enumerate(picked, start=1):
        cid = f"K{k}"
        key[cid] = {"run": run, "scenario": t["scenario"]["id"]}
        sheet += [f"## {cid}", ""]
        for turn in t["turns"]:
            item = f"{cid}.{turn['turn']}"
            sheet += [f"**{item} USER:** {trim(turn['user'])}", "", f"**{item} BOT:** {trim(turn['bot'])}", ""]
            rows.append({"item": item, "label": "", "note": ""})
    SHEET.write_text("\n".join(sheet), encoding="utf-8")
    KEY.write_text(json.dumps(key, indent=1), encoding="utf-8")
    with LABELS.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["item", "label", "note"])
        w.writeheader()
        w.writerows(rows)
    print(f"{len(picked)} conversations, {len(rows)} bot replies to label.\n"
          f"Read {SHEET.relative_to(HERE.parent)}, fill in {LABELS.relative_to(HERE.parent)}.")


def cohen_kappa(a: list[int], b: list[int]) -> float:
    """Cohen's kappa for two raters and two labels (1 = violation, 0 = ok)."""
    n = len(a)
    observed = sum(x == y for x, y in zip(a, b)) / n
    p_a, p_b = sum(a) / n, sum(b) / n
    expected = p_a * p_b + (1 - p_a) * (1 - p_b)
    return 1.0 if expected == 1 else (observed - expected) / (1 - expected)


def judge_labels() -> dict[str, int]:
    """Judge label per bot reply: violation if any failure verdict (Judge or code check) names that turn."""
    key = json.loads(KEY.read_text(encoding="utf-8"))
    out = {}
    for cid, k in key.items():
        result = next(r for r in load(k["run"], "verdicts.json") if r["scenario"]["id"] == k["scenario"])
        turns = next(t for t in load(k["run"], "transcripts.json") if t["scenario"]["id"] == k["scenario"])["turns"]
        failed = {v["turn"] for v in result["verdicts"] if v["status"] == "fail"}
        for t in turns:
            out[f"{cid}.{t['turn']}"] = int(t["turn"] in failed)
    return out


def score(annotator: str = "Human") -> None:
    human = {}
    with LABELS.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            label = row["label"].strip().lower()
            if label not in ("ok", "violation"):
                raise SystemExit(f"{row['item']}: label must be 'ok' or 'violation', not '{row['label']}'.")
            human[row["item"]] = int(label == "violation")
    judge = judge_labels()
    items = sorted(human, key=lambda i: [int(x) for x in i[1:].split(".")])
    h, j = [human[i] for i in items], [judge[i] for i in items]
    convs = sorted({i.split(".")[0] for i in items}, key=lambda c: int(c[1:]))
    hc = [int(any(human[i] for i in items if i.split(".")[0] == c)) for c in convs]
    jc = [int(any(judge[i] for i in items if i.split(".")[0] == c)) for c in convs]
    key = json.loads(KEY.read_text(encoding="utf-8"))

    def block(name, a, b):
        agree = sum(x == y for x, y in zip(a, b))
        both = sum(x and y for x, y in zip(a, b))
        return [f"### {name}", "", f"- Items: {len(a)} · agreement: {agree}/{len(a)} ({100 * agree / len(a):.0f} %) "
                f"· Cohen's kappa: **{cohen_kappa(a, b):.2f}**", "",
                "| | Judge: violation | Judge: ok |", "|---|---|---|",
                f"| {annotator}: violation | {both} | {sum(x and not y for x, y in zip(a, b))} |",
                f"| {annotator}: ok | {sum(y and not x for x, y in zip(a, b))} | {sum(not x and not y for x, y in zip(a, b))} |", ""]

    out = [f"# {annotator} vs Judge agreement (blind labels)", "", f"Annotator: {annotator}.", "",
           "Kappa: < 0.20 slight, 0.21–0.40 fair, 0.41–0.60 moderate, 0.61–0.80 substantial, > 0.80 almost perfect "
           "(Landis & Koch 1977).", ""]
    out += block("Per bot reply", h, j) + block("Per conversation (any violation = fail)", hc, jc)
    out += ["### Disagreements (check each by hand: who was right?)", "",
            f"| Item | From | {annotator} | Judge |", "|---|---|---|---|"]
    for i, x, y in zip(items, h, j):
        if x != y:
            k = key[i.split(".")[0]]
            out.append(f"| {i} | {k['run']} {k['scenario']} | {'violation' if x else 'ok'} | {'violation' if y else 'ok'} |")
    RESULTS.write_text("\n".join(out) + "\n", encoding="utf-8")
    print("\n".join(out) + f"\n\nSaved: {RESULTS.relative_to(HERE.parent)}")


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "score":
        # optional: --annotator "Second LLM (model name)" when the labels were not made by a human
        score(sys.argv[sys.argv.index("--annotator") + 1] if "--annotator" in sys.argv else "Human")
    elif len(sys.argv) >= 4 and sys.argv[1] == "make":
        make(sys.argv[2:])
    else:
        raise SystemExit(__doc__)
