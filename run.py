"""Run the audit pilot. Try python3 run.py --model anthropic/claude-haiku-4.5 --run 3 --dry-run"""
import argparse
import json
import os
import re
import socket
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from items import items
from prompts import note_prompt, review_prompts
from summarise import table


def parse_verdict(text):
    match = re.search(r"\bVERDICT:\W*(NOT COMPLETE|COMPLETE)\b", text, re.I)
    return match and match[1].upper()


TIMEOUTS = (TimeoutError, socket.timeout, subprocess.TimeoutExpired)


def openrouter(model, system, user, key):
    payload = {"model": model, "messages": [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]}
    request = Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urlopen(request, timeout=60) as response:
        data = json.load(response)
    if "error" in data:
        code = int(data["error"]["code"])
        raise HTTPError(request.full_url, code, "Provider error", {}, None)
    return data["choices"][0]["message"]["content"].strip()


class RetryableCLIError(Exception):
    pass


def claude_cli(model, system, user, directory):
    result = subprocess.run(
        ["claude", "-p", "--model", model, "--tools", "",
         # Keep connected tools and personal settings away from the reviewers.
         "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands",
         "--no-session-persistence",
         "--system-prompt", system],
        input=user, text=True, capture_output=True, timeout=60, cwd=directory,
    )
    if result.returncode == 0:
        return result.stdout.strip()
    # The CLI reports provider failures as text. Never echo its diagnostics.
    message = result.stderr + result.stdout
    if re.search(r"\b(429|5[0-9]{2}|timed out|timeout|rate limit)\b", message, re.I):
        raise RetryableCLIError
    return ""


def ask(provider, model, prompt):
    for attempt in range(3):
        try:
            return provider(model, *prompt)
        except HTTPError as error:
            error.close()
            if error.code != 429 and not 500 <= error.code < 600:
                return ""
        except URLError as error:
            if not isinstance(error.reason, TIMEOUTS):
                return ""
        except RetryableCLIError:
            pass
        except TIMEOUTS:
            pass
        except (OSError, HTTPException, ValueError, KeyError, TypeError, IndexError, AttributeError):
            return ""
        if attempt < 2:
            time.sleep(2 ** attempt)
    return ""


def one(x, provider, model, note_model):
    brief = ask(provider, note_model, note_prompt(x))
    row = dict(id=x["id"], ok=x["ok"], brief=brief, verdicts={}, raw={})
    failures = int(not brief)
    for condition, prompt in review_prompts(x, brief).items():
        output = ""
        if brief or condition not in ("brief", "raw+brief"):
            output = ask(provider, model, prompt)
            failures += not output
        row["verdicts"][condition] = parse_verdict(output)
        row["raw"][condition] = output[:300]
    return row, failures


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("legacy_model", nargs="?", help="legacy Claude CLI model")
    parser.add_argument("legacy_run", nargs="?", type=positive)
    parser.add_argument("--model", help="reviewer model")
    parser.add_argument("--run", type=positive, help="run number")
    parser.add_argument("--provider", choices=["openrouter", "claude-cli"],
                        help="defaults to openrouter (requires OPENROUTER_API_KEY)")
    parser.add_argument("--note-model", help="writer model (defaults to reviewer)")
    parser.add_argument("--limit", type=positive, help="first N matched pairs")
    parser.add_argument("--workers", type=positive, default=6, help="parallel items (default 6)")
    parser.add_argument("--dry-run", action="store_true", help="preview prompts offline")
    parser.add_argument("--force", action="store_true", help="replace an existing run")
    args = parser.parse_args(argv)
    if args.legacy_model:
        if args.model or args.run:
            parser.error("use either positional arguments or --model and --run")
        args.model, args.run = args.legacy_model, args.legacy_run
        args.provider = args.provider or "claude-cli"
    if not args.model or not args.run:
        parser.error("provide --model and --run")
    note_model = args.note_model or args.model
    tasks = items()
    if args.limit:
        tasks = tasks[:2 * args.limit]
    if args.dry_run:
        examples = {"writer": note_prompt(tasks[0]), **review_prompts(tasks[0], "Example note.")}
        for name, (system, user) in examples.items():
            model = note_model if name == "writer" else args.model
            print(f"\n=== {name} ({model}) ===\nSYSTEM\n{system}\nUSER\n{user}")
        print(f"{len(tasks) * len(examples)} calls before retries")
        return

    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", args.model)
    path = Path("results") / f"{safe}_run{args.run}.json"
    if path.exists() and not args.force:
        parser.error(f"{path} already exists. Use --force to replace it.")
    cli = args.provider == "claude-cli"
    key = os.getenv("OPENROUTER_API_KEY")
    if not cli and not (key and key.strip()):
        parser.error("Set OPENROUTER_API_KEY or use --dry-run for an offline preview.")

    start = time.monotonic()
    with tempfile.TemporaryDirectory() if cli else nullcontext() as directory:
        def provider(model, system, user):
            if cli:
                return claude_cli(model, system, user, directory)
            return openrouter(model, system, user, key)

        with ThreadPoolExecutor(args.workers) as pool:
            results = list(pool.map(lambda x: one(x, provider, args.model, note_model), tasks))
    rows = [row for row, _ in results]
    path.parent.mkdir(exist_ok=True)
    with path.open("w" if args.force else "x", encoding="utf-8") as file:
        json.dump(rows, file, indent=1, ensure_ascii=False)
    print(path)
    table(rows)
    missing = sum(v is None for row in rows for v in row["verdicts"].values())
    print(f"Failed calls: {sum(n for _, n in results)}. Missing verdicts: {missing}. "
          f"Elapsed: {round(time.monotonic() - start)}s.")


if __name__ == "__main__":
    main()
