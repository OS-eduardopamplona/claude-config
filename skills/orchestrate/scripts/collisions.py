"""What Eduardo's open pull requests in one clone do to each other, for the orchestrate skill's tick.

usage: python -I collisions.py <clone path> <state dir>

Prints the open PR count and the ones conflicting with the default branch, the pairs of ready PRs whose heads conflict,
every conflicting pair with its files, and the files two or more open PRs edit (a PR stacked on another doesn't count
its base's files). Pair and file results are cached in <state dir>/collisions-<clone name>.json, so only heads that
moved are computed again. Needs `git` and `gh` on PATH; standard library only.
"""
import collections
import concurrent.futures
import json
import os
import subprocess
import sys

COLLISION_ROWS = 8
WORKERS = 4


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)


def open_prs(repo):
    out = subprocess.run(["gh", "pr", "list", "--author", "@me", "--state", "open", "--limit", "60", "--json",
                          "number,headRefOid,headRefName,baseRefName,mergeable,isDraft"],
                         cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    if out.returncode:
        sys.exit(f"collision check failed: gh pr list: {out.stderr.strip()[:200]}")
    return sorted(json.loads(out.stdout or "[]"), key=lambda pr: pr["number"])


def merge_pair(repo, first, second):
    out = git(repo, "merge-tree", "--write-tree", "--name-only", "--no-messages", first, second)
    if out.returncode not in (0, 1):
        return None
    return sorted(set(filter(None, map(str.strip, out.stdout.split("\n")[1:])))) if out.returncode else []


def changed_files(repo, base, head):
    out = git(repo, "diff", "--name-only", f"{base}...{head}")
    return [path for path in map(str.strip, out.stdout.split("\n")) if path] if out.returncode == 0 else None


def collisions_of(repo, prs, trunk, known, files_known):
    head_of = {pr["headRefName"]: pr["headRefOid"] for pr in prs}
    number_of = {pr["headRefName"]: pr["number"] for pr in prs}
    master = git(repo, "rev-parse", trunk).stdout.strip()
    base_of = {pr["number"]: head_of.get(pr["baseRefName"]) or master for pr in prs}
    files_now = {f"{base_of[pr['number']]} {pr['headRefOid']}": files_known.get(f"{base_of[pr['number']]} {pr['headRefOid']}") for pr in prs}
    todo = [key for key, value in files_now.items() if value is None]
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for key, changed in zip(todo, pool.map(lambda key: changed_files(repo, *key.split()), todo)):
            files_now[key] = changed
    failed = [key for key, value in files_now.items() if value is None]
    files_now = {key: value for key, value in files_now.items() if value is not None}
    editors = collections.defaultdict(list)
    for pr in prs:
        for path in files_now.get(f"{base_of[pr['number']]} {pr['headRefOid']}", []):
            editors[path].append(pr["number"])
    stacked_on = {pr["number"]: number_of.get(pr["baseRefName"]) for pr in prs}
    shared = {path: [n for n in numbers if stacked_on[n] not in numbers] for path, numbers in editors.items()}
    keys = {(first["number"], second["number"]): f"{first['headRefOid']} {second['headRefOid']} {master}"
            for index, first in enumerate(prs) for second in prs[index + 1:]}
    merged = {key: known[key] for key in keys.values() if key in known}
    fresh = [key for key in keys.values() if key not in merged]
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for key, files in zip(fresh, pool.map(lambda key: merge_pair(repo, *key.split()[:2]), fresh)):
            if files is not None:
                merged[key] = files
    pairs = [(first, second, merged[key]) for (first, second), key in keys.items() if merged.get(key)]
    return pairs, {path: numbers for path, numbers in shared.items() if len(numbers) > 1}, merged, files_now, failed


def report(name, prs, pairs, shared):
    numbered = lambda numbers: ", ".join(f"#{n}" for n in numbers)
    dirty = [pr["number"] for pr in prs if pr.get("mergeable") == "CONFLICTING"]
    lines = [f"open PRs in {name}: {len(prs)}" + (f"; conflict with the default branch: {numbered(dirty)}" if dirty else "")]
    ready = {pr["number"] for pr in prs if not pr.get("isDraft")}
    ready_pairs = [(a, b, files) for a, b, files in pairs if a in ready and b in ready]
    lines += [f"ready pairs: #{a} x #{b}: " + ", ".join(os.path.basename(f) for f in files) for a, b, files in ready_pairs] or ["ready pairs: none conflict"]
    if pairs:
        counts = collections.Counter(n for a, b, _ in pairs for n in (a, b))
        most = min(counts, key=lambda n: (-counts[n], n))
        lines.append(f"collisions between open PRs: {len(pairs)} pair(s)"
                     + (f"; #{most} collides with {counts[most]}: merge it after them, so it resolves once" if counts[most] > 1 else ""))
        for a, b, files in pairs[:COLLISION_ROWS]:
            lines.append(f"  #{a} x #{b}: " + ", ".join(os.path.basename(f) for f in files[:4]) + (f" +{len(files) - 4}" if len(files) > 4 else ""))
    if shared:
        lines.append(f"files two or more open PRs edit ({len(shared)}): a ticket on one starts from that PR's head")
        for path, numbers in sorted(shared.items(), key=lambda item: (-len(item[1]), item[0]))[:COLLISION_ROWS]:
            lines.append(f"  {os.path.basename(path)}: {numbered(numbers)}")
    return lines


def read_cache(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write_cache(path, data):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(path + ".tmp", path)


def default_branch(repo):
    head = git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").stdout.strip()
    if head:
        return head
    for name in ("origin/main", "origin/master"):
        if git(repo, "rev-parse", "--verify", "-q", name).returncode == 0:
            return name
    sys.exit("collision check failed: no origin/HEAD, origin/main or origin/master")


def main(repo, state_dir):
    trunk = default_branch(repo)
    prs = open_prs(repo)
    git(repo, "fetch", "-q", "origin", trunk.split("/", 1)[-1], *[f"refs/pull/{pr['number']}/head" for pr in prs])
    name = os.path.basename(repo.rstrip("/\\"))
    cache = os.path.join(state_dir, f"collisions-{name}.json")
    saved = read_cache(cache)
    pairs, shared, merged, files, failed = collisions_of(repo, prs, trunk, saved.get("pairs", {}), saved.get("files", {}))
    write_cache(cache, {"pairs": merged, "files": files})
    lines = report(name, prs, pairs, shared)
    if failed:
        lines.append(f"collision check incomplete: git diff failed for {len(failed)} PR head(s)")
    print("\n".join(lines))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
