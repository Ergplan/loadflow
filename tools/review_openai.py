#!/usr/bin/env python3
"""
Independent code review of GridFold AI by an OpenAI model.

A reviewer from a different model family than the one that wrote the code
catches different mistakes. This script sends a git diff (and the rules the code
must follow) to the OpenAI API and writes the findings to docs/reviews/.

Run it on your own computer, where the key stays:

    export OPENAI_API_KEY=...            # or put OPENAI_API_KEY=... in ~/.gridfold/engine.env
    python3 tools/review_openai.py                   # changes in the last 5 commits
    python3 tools/review_openai.py --since 2488927   # changes since a commit
    python3 tools/review_openai.py --files engine/gridfold_engine/faults.py engine/gridfold_engine/adjust.py

Options: --model (default $OPENAI_REVIEW_MODEL or gpt-5), --max-chars per request,
--dry-run to see what would be sent without calling the API.
Uses only the Python standard library. The key is never printed or written.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import subprocess  # noqa: S404 - runs git on the local repository only
import sys
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
API = "https://api.openai.com/v1/chat/completions"

RULES = """\
GridFold AI is a PSS/E-style power-system study tool. Engine: Python, FastAPI, ANDES,
numpy/scipy, runs on a Mac mini behind a tunnel. Web: React/Vite on Vercel; a Vercel
function proxies the public website to the engine and adds the engine token.

Rules the code must follow:
1. Every number shown to a user comes from a study the engine ran; nothing estimated.
2. Assumed data (e.g. zero-sequence data) is listed with the result.
3. Public requests may only name a built-in case or an uploaded case id, never a path.
4. Secrets (engine token, API keys) never reach the browser, logs or files in the repo.
5. A study must not hang or exhaust the engine: bounded loops, clamped settings.
6. Results must be physically right: per-unit bases, transformer taps and phase shifts,
   sign conventions, IEC 60909 factors, sequence networks.
"""

ASK = """\
Review the change below as a senior power-systems software engineer. Report only real
problems: bugs, wrong engineering maths, security issues, unhandled failure modes,
rule violations (rules above), and missing tests for risky logic. No style comments.

For each finding give: severity (high / medium / low), file and line, what is wrong,
a concrete failure case, and the fix. If something cannot be judged from the diff,
say so instead of guessing. End with a one-line verdict. If there are no real
problems, say that plainly."""


def key() -> str:
    k = os.environ.get("OPENAI_API_KEY", "").strip()
    if not k:
        env = pathlib.Path.home() / ".gridfold" / "engine.env"
        if env.exists():
            for line in env.read_text().splitlines():
                if line.strip().startswith("OPENAI_API_KEY="):
                    k = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not k:
        sys.exit("No OPENAI_API_KEY: export it in this terminal or add a line OPENAI_API_KEY=... to ~/.gridfold/engine.env")
    return k


def git(*args) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout  # noqa: S603,S607


def material(a) -> tuple[str, str]:
    if a.files:
        parts = []
        for f in a.files:
            p = ROOT / f
            text = p.read_text(encoding="utf-8", errors="replace")
            parts.append(f"===== {f} =====\n" + "\n".join(f"{i + 1:5d}  {l}" for i, l in enumerate(text.splitlines())))
        return "files " + ", ".join(a.files), "\n\n".join(parts)
    since = a.since or f"HEAD~{a.commits}"
    diff = git("diff", "--unified=8", since, "HEAD", "--", ".", ":(exclude)*.json", ":(exclude)*.lock",
               ":(exclude)web/package-lock.json", ":(exclude)*.raw", ":(exclude)*.png")
    log = git("log", "--oneline", f"{since}..HEAD")
    return f"changes {since}..HEAD", f"Commits:\n{log}\n\n{diff}"


def chunks(text: str, size: int) -> list[str]:
    """Split a diff at file boundaries into requests of at most `size` characters."""
    if len(text) <= size:
        return [text]
    pieces = text.split("\ndiff --git ")
    blocks = [pieces[0]] + ["diff --git " + p for p in pieces[1:]]
    out, cur = [], ""
    for block in blocks:
        while len(block) > size:
            if cur:
                out.append(cur); cur = ""
            out.append(block[:size]); block = block[size:]
        if cur and len(cur) + len(block) + 1 > size:
            out.append(cur); cur = ""
        cur = cur + "\n" + block if cur else block
    if cur:
        out.append(cur)
    return out


def ask(k: str, model: str, content: str) -> str:
    body = json.dumps({"model": model, "messages": [
        {"role": "system", "content": RULES},
        {"role": "user", "content": ASK + "\n\n" + content}]}).encode()
    req = urllib.request.Request(API, data=body, headers={"Authorization": f"Bearer {k}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:  # noqa: S310 - fixed https endpoint
            return json.loads(r.read())["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:500]
        if e.code == 404 or "model" in detail.lower():
            sys.exit(f"The model {model!r} was refused ({e.code}). Pick one your account has with --model. {detail}")
        sys.exit(f"OpenAI API error {e.code}: {detail}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", help="commit to compare against (default: HEAD~N)")
    ap.add_argument("--commits", type=int, default=5)
    ap.add_argument("--files", nargs="*", help="review whole files instead of a diff")
    ap.add_argument("--model", default=os.environ.get("OPENAI_REVIEW_MODEL", "gpt-5"))
    ap.add_argument("--max-chars", type=int, default=180_000)
    ap.add_argument("--dry-run", action="store_true", help="show what would be sent, without calling the API")
    a = ap.parse_args()
    what, text = material(a)
    parts = chunks(text, a.max_chars)
    if a.dry_run:
        print(f"{what}: {len(text):,} characters in {len(parts)} request(s) of " + ", ".join(f"{len(p):,}" for p in parts))
        return
    k = key()
    print(f"Reviewing {what} with {a.model} in {len(parts)} request(s)…")
    answers = []
    for i, part in enumerate(parts, 1):
        print(f"  part {i}/{len(parts)}")
        answers.append(ask(k, a.model, part))
    head = git("rev-parse", "--short", "HEAD").strip()
    out_dir = ROOT / "docs" / "reviews"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"review-{dt.date.today().isoformat()}-{head}.md"
    out.write_text(f"# Independent review ({a.model})\n\nScope: {what}, at {head}.\n\n"
                   + "\n\n---\n\n".join(answers) + "\n")
    print(f"Written to {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
