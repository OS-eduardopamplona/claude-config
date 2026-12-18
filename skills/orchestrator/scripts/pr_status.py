"""One line per open PR of yours whose title starts with an RDMST key, for `orch.py on --status-cmd`.

usage: python -I pr_status.py <owner/repo> [<owner/repo> ...]

Each line: key, repo#n, draft or ready, CI state, review decision, unresolved threads, auto-merge on or off. CI is the
GitHub check rollup; in OutSystems.ModelExtensions it is the Azure pipeline 432 check, or for a draft (which gets no
PR build) the latest 432 run queued on its branch. A ModelExtensions block ends with its ready-PR count against
MAX_READY_PRS. Needs `gh` (and `az` for the draft builds) on PATH; standard library only.
"""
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

QUERY = """query($owner: String!, $name: String!) {
  viewer { login }
  repository(owner: $owner, name: $name) {
    pullRequests(states: OPEN, first: 100, orderBy: {field: CREATED_AT, direction: ASC}) {
      nodes {
        number title isDraft headRefName reviewDecision author { login } autoMergeRequest { enabledAt }
        reviewThreads(first: 100) { nodes { isResolved } }
        commits(last: 1) { nodes { commit { statusCheckRollup { state
          contexts(first: 100) { nodes { __typename
            ... on StatusContext { context state targetUrl }
            ... on CheckRun { name status conclusion detailsUrl } } } } } } }
      }
    }
  }
}"""


def run(command, timeout=120):
    out = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if out.returncode != 0:
        raise RuntimeError((out.stderr or out.stdout).strip().splitlines()[-1:] or [f"exit {out.returncode}"])
    return out.stdout


def open_prs(repo):
    owner, name = repo.split("/", 1)
    data = json.loads(run([GH, "api", "graphql", "-f", f"query={QUERY}", "-F", f"owner={owner}", "-F", f"name={name}"]))["data"]
    me = data["viewer"]["login"].lower()
    return [pr for pr in data["repository"]["pullRequests"]["nodes"] if (pr.get("author") or {}).get("login", "").lower() == me]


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
    return (f"{key} {repo}#{pr['number']} {'draft' if pr['isDraft'] else 'ready'} ci={ci_of(repo, pr)} "
            f"review={pr.get('reviewDecision') or 'NONE'} threads={unresolved} automerge={'on' if pr.get('autoMergeRequest') else 'off'}")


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
