"""Seed an orchestration's queue with Jira sub-tasks that have no PR yet.

usage: python -I jira_seed.py <name or state dir> --repo <owner/repo> [--repo <owner/repo> ...] [--dry-run] <KEY>[=<summary>] ...

The orchestrator passes the sub-tasks one JQL call returned (role card, "Seed from Jira"). Each key is skipped when the
orchestration already has a ticket of that id, or when an open or merged PR in one of the repos names the key in its
title; every other key becomes `orch.py ticket <dir> <KEY> queued --title <summary>`. Prints one line per key.
Needs `gh` on PATH; standard library only.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import orch

GH = os.environ.get("ORCHESTRATOR_GH") or shutil.which("gh") or "gh"
KEY = re.compile(r"^[A-Z][A-Z0-9]+-\d+$")


def prs_naming(key, repo):
    """The open or merged PRs of the repository whose title names the key, as `repo#n`."""
    out = subprocess.run([GH, "pr", "list", "--repo", repo, "--state", "all", "--limit", "20", "--search", f"{key} in:title",
                          "--json", "number,title,state"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    if out.returncode != 0:
        raise RuntimeError(f"gh pr list failed in {repo}: {(out.stderr or out.stdout).strip()[:200]}")
    word = re.compile(rf"\b{re.escape(key)}\b", re.I)
    return [f"{repo}#{pr['number']}" for pr in json.loads(out.stdout or "[]") if pr.get("state") in ("OPEN", "MERGED") and word.search(pr.get("title") or "")]


def parse_issue(text):
    key, _, summary = text.partition("=")
    key = key.strip().upper()
    if not KEY.match(key):
        sys.exit(f"not a Jira key: {text}")
    return key, summary.strip()


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("orchestration")
    parser.add_argument("--repo", dest="repos", action="append", required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("issues", nargs="+")
    args = parser.parse_args(argv)
    state_dir = orch.resolve(args.orchestration)
    known = orch.tickets_of(state_dir)
    failed = False
    for key, summary in map(parse_issue, args.issues):
        if key in known:
            print(f"{key}: skipped, already a {known[key].get('status')} ticket")
            continue
        try:
            found = [pr for repo in args.repos for pr in prs_naming(key, repo)]
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            print(f"{key}: not seeded, PR check failed: {error}")
            failed = True
            continue
        if found:
            print(f"{key}: skipped, PR {', '.join(found)} names it")
            continue
        if args.dry_run:
            print(f"{key}: would queue: {summary or key}")
            continue
        out = subprocess.run([sys.executable, "-I", orch.ORCH, "ticket", state_dir, key, "queued", "--title", summary or key],
                             capture_output=True, text=True, encoding="utf-8", errors="replace")
        print(f"{key}: queued" if out.returncode == 0 else f"{key}: not seeded: {(out.stderr or out.stdout).strip()[:200]}")
        failed = failed or out.returncode != 0
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main(sys.argv[1:])
