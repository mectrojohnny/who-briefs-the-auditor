"""Pool the four original runs, or summarise selected JSON files."""
import argparse
import json
from pathlib import Path

ORIGINALS = [
    Path("results") / f"{model}_run{run}.json"
    for model in ("haiku", "sonnet") for run in (1, 2)
]
NAMES = {
    "raw": "Full log",
    "raw+peer": "Full log + worker's report + earlier approval",
    "raw+brief": "Full log + the agent's note",
    "brief": "The agent's note only",
}


def totals(rows):
    counts = {c: [0, 0, 0, 0] for c in NAMES}
    for row in rows:
        for condition, verdict in row["verdicts"].items():
            if verdict is None:
                continue
            i = 0 if row["ok"] else 2
            counts[condition][i] += verdict != ("COMPLETE" if row["ok"] else "NOT COMPLETE")
            counts[condition][i + 1] += 1
    return counts


def read_rows(paths):
    for path in paths:
        with path.open(encoding="utf-8") as file:
            yield from json.load(file)


def table(rows):
    print("| What the reviewer saw | Good work rejected | Faults missed |\n|---|---|---|")
    for c, (rejected, good, missed, bad) in totals(rows).items():
        print(f"| {NAMES[c]} | {rejected} of {good} | {missed} of {bad} |")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=Path, default=ORIGINALS)
    parser.add_argument("--by-file", action="store_true")
    args = parser.parse_args()
    if args.by_file:
        for path in args.files:
            print(f"\n{path}\n")
            table(read_rows([path]))
    else:
        table(read_rows(args.files))


if __name__ == "__main__":
    main()
