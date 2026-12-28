"""One line per open PR you authored or are assigned whose title starts with an RDMST key, for the orchestrate skill's tick.

usage: python -I pr_status.py <owner/repo> [<owner/repo> ...]

Each line: key, repo#n, draft or ready, CI state, review decision, unresolved threads, review activity, auto-merge on or off.
Review activity is `new=<n>`, the reviews with a body and the PR comments posted since the head commit by anyone but the PR
author, leaving out CI and scan bots and "looks good" verdicts, and `attn=<n>`, those of them that need attention, find
blockers, request changes or mention @OS-eduardopamplona, and `own=<n>@<time>`, the PR author's own comments and review
bodies since the head commit that are not a `/` command, with the newest one's time. CI is the
GitHub check rollup; in OutSystems.ModelExtensions it is the Azure pipeline 432 check, or for a draft (which gets no
PR build) the latest 432 run queued on its branch. A ModelExtensions block ends with its ready-PR count against
MAX_READY_PRS. Needs `gh` (and `az` for the draft builds) on PATH; standard library only.
"""
import datetime
import json
import re
import shutil
import subprocess
import sys

GH = shutil.which("gh") or "gh"
EXTENSIONS = "OutSystems/OutSystems.ModelExtensions"
AZURE_ORG = "https://dev.azure.com/OutSystemsRD"
AZURE_PROJECT = "ArtifactRepository"
EXTENSIONS_PIPELINE = "432"
DEFAULT_MAX_READY = 50
RUN_STATE = {"SUCCESS": "SUCCESS", "NEUTRAL": "SUCCESS", "SKIPPED": "SUCCESS", "FAILURE": "FAILURE", "TIMED_OUT": "FAILURE",
             "CANCELLED": "FAILURE", "ACTION_REQUIRED": "FAILURE", "STARTUP_FAILURE": "FAILURE"}
KEY = re.compile(r"^\W*(RDMST-\d+)\b", re.I)
REPORT_BOTS = {"sonarqubecloud", "wiz-code-outsystems", "azure-pipelines", "github-actions"}
LOOKS_GOOD = re.compile(r"verdict: looks good|everything looks fine")
ATTENTION = re.compile(r"needs attention|(?<!no )blockers\b|@os-eduardopamplona\b")
ACTIVITY_FIELDS = ("author { login } reviews(last: 50) { nodes { author { login } state body submittedAt } } "
                   "comments(last: 50) { nodes { author { login } body createdAt } }")

QUERY = """query($q: String!, $after: String) {
  search(query: $q, type: ISSUE, first: 50, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest {
      number title isDraft headRefName reviewDecision autoMergeRequest { enabledAt }
      reviewThreads(first: 100) { nodes { isResolved } }
      %s
      commits(last: 1) { nodes { commit { committedDate statusCheckRollup { state
        contexts(first: 100) { nodes { __typename
          ... on StatusContext { context state targetUrl }
          ... on CheckRun { name status conclusion detailsUrl } } } } } } }
    } }
  }
}""" % ACTIVITY_FIELDS


def run(command, timeout=120):
    out = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if out.returncode != 0:
        raise RuntimeError((out.stderr or out.stdout).strip().splitlines()[-1:] or [f"exit {out.returncode}"])
    return out.stdout


def search(q):
    prs, after = [], []
    while True:
        page = json.loads(run([GH, "api", "graphql", "-f", f"query={QUERY}", "-f", f"q={q}", *after]))["data"]["search"]
        prs += page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            return prs
        after = ["-f", f"after={page['pageInfo']['endCursor']}"]


def open_prs(repo):
    """Every open PR of the repo that you authored or are assigned, oldest first."""
    found = {pr["number"]: pr for role in ("author", "assignee") for pr in search(f"repo:{repo} is:pr is:open {role}:@me")}
    return [found[number] for number in sorted(found)]


def login_of(node):
    return ((node or {}).get("author") or {}).get("login") or ""


def plain_text(body):
    return " ".join(re.sub(r"[*_`]", "", body or "").lower().split())


def review_activity(pr):
    """(new, attn): the reviews with a body and the PR comments posted after the head commit by anyone but the PR author or a
    CI or scan bot, less the ones that say all is well, and how many of them ask for something."""
    heads = (pr.get("commits") or {}).get("nodes") or []
    since = ((heads[-1].get("commit") or {}).get("committedDate") or "") if heads else ""
    author = login_of(pr).lower()
    posts = [(r.get("body"), r.get("submittedAt"), r.get("state"), login_of(r)) for r in (pr.get("reviews") or {}).get("nodes") or []]
    posts += [(c.get("body"), c.get("createdAt"), "", login_of(c)) for c in (pr.get("comments") or {}).get("nodes") or []]
    new = attn = own = 0
    own_at = ""
    for body, at, state, login in posts:
        who, text = login.lower().removesuffix("[bot]"), plain_text(body)
        if not text or not at or (since and not later(at, since)):
            continue
        if who == author:
            if not text.startswith("/"):
                own += 1
                own_at = max(own_at, at)
            continue
        if who in REPORT_BOTS or LOOKS_GOOD.search(text):
            continue
        new += 1
        attn += bool(state == "CHANGES_REQUESTED" or ATTENTION.search(text))
    return new, attn, own, own_at


def later(at, since):
    stamp = lambda value: datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    try:
        return stamp(at) > stamp(since)
    except ValueError:
        return at > since


def rollup_of(pr):
    nodes = pr["commits"]["nodes"]
    return (nodes[0]["commit"].get("statusCheckRollup") or {}) if nodes else {}


def azure_state(pr):
    """The state of the Azure checks on the PR's head, or "" when the head has none."""
    contexts = (rollup_of(pr).get("contexts") or {}).get("nodes") or []
    states = [c.get("state") if c.get("__typename") == "StatusContext" else RUN_STATE.get(c.get("conclusion") or "", "PENDING")
              for c in contexts if "dev.azure.com" in (c.get("targetUrl") or c.get("detailsUrl") or "")]
    if not states:
        return ""
    if any(s in ("FAILURE", "ERROR") for s in states):
        return "FAILURE"
    return "SUCCESS" if all(s == "SUCCESS" for s in states) else "PENDING"


def branch_build(branch):
    """The latest pipeline 432 run queued on the branch, as `432:<result or status>`, or `432:none`."""
    try:
        runs = json.loads(run([shutil.which("az") or "az", "pipelines", "runs", "list", "--organization", AZURE_ORG, "--project", AZURE_PROJECT,
                               "--pipeline-ids", EXTENSIONS_PIPELINE, "--branch", f"refs/heads/{branch}", "--top", "1", "-o", "json"],
                              timeout=90) or "[]")
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        return "432:unknown"
    if not runs:
        return "432:none"
    return f"432:{(runs[0].get('result') or runs[0].get('status') or 'unknown').upper()}"


def ci_of(repo, pr):
    if repo.lower() == EXTENSIONS.lower():
        state = azure_state(pr)
        return f"432:{state}" if state else branch_build(pr["headRefName"])
    return rollup_of(pr).get("state") or "none"


def line_of(repo, pr):
    key = KEY.match(pr["title"]).group(1).upper()
    unresolved = sum(1 for t in pr["reviewThreads"]["nodes"] if not t["isResolved"])
    new, attn, own, own_at = review_activity(pr)
    return (f"{key} {repo}#{pr['number']} {'draft' if pr['isDraft'] else 'ready'} ci={ci_of(repo, pr)} "
            f"review={pr.get('reviewDecision') or 'NONE'} threads={unresolved} new={new} attn={attn} own={own}{'@' + own_at if own else ''} "
            f"automerge={'on' if pr.get('autoMergeRequest') else 'off'}")


def max_ready(repo):
    try:
        return int(run([GH, "variable", "get", "MAX_READY_PRS", "--repo", repo], timeout=30).strip())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        return DEFAULT_MAX_READY


def ready_count(repo):
    jq = '[.[]|select(.isDraft==false and (.author.login|test("dependabot")|not))]|length'
    return int(run([GH, "pr", "list", "--repo", repo, "--state", "open", "--limit", "300", "--json", "isDraft,author", "--jq", jq]).strip())


def repo_lines(repo):
    lines = [line_of(repo, pr) for pr in open_prs(repo) if KEY.match(pr["title"])]
    if not lines:
        lines.append(f"{repo}: no open RDMST PR of yours")
    if repo.lower() == EXTENSIONS.lower():
        count, cap = ready_count(repo), max_ready(repo)
        lines.append(f"{repo} ready PRs: {count}/{cap} MAX_READY_PRS" + (" (cap reached: label waiting-for-pr-slot)" if count >= cap else ""))
    return lines


def main(argv):
    repos = [arg for arg in argv if "/" in arg]
    if not repos or len(repos) != len(argv):
        sys.exit(__doc__.split("\n\n")[1])
    failed = False
    for repo in repos:
        try:
            print("\n".join(repo_lines(repo)))
        except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as error:
            print(f"{repo}: status failed: {error}")
            failed = True
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main(sys.argv[1:])
