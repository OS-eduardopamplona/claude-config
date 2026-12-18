#!/usr/bin/env python3
"""Bring a PR branch onto master after its base PR squash-merged.

Step 1 merges the base's final head into the branch. Step 2 merges master with a tree computed against the base's
head as merge base, so the add/add conflicts that come only from the squash disappear. Commits are made by plain
`git merge` and `git commit`: signed, hooked. Nothing is pushed.

  python restack.py --worktree <path> --base-head <sha> [--master origin/master] [--dry-run]
Exit codes: 0 done or dry-run clean, 1 conflicts or a step failed (worktree restored), 2 bad input.
"""
import argparse
import subprocess
import sys


def git(wt, *args, ok=(0,)):
    r = subprocess.run(["git", "-C", wt, *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode not in ok:
        raise RuntimeError("git %s failed (%d): %s" % (" ".join(args), r.returncode, (r.stderr or r.stdout).strip()))
    return r


def is_ancestor(wt, a, b):
    return git(wt, "merge-base", "--is-ancestor", a, b, ok=(0, 1)).returncode == 0


def merge_tree(wt, *args):
    """Returns (tree or None when conflicted, conflicted file names)."""
    r = git(wt, "merge-tree", "--write-tree", "--name-only", *args, ok=(0, 1))
    lines = r.stdout.splitlines()
    tree = lines[0].strip() if lines else ""
    files = []
    for line in lines[1:]:
        if not line.strip():
            break
        files.append(line.strip())
    return (tree if r.returncode == 0 else None), files


def fail(msg):
    print("STOP: " + msg)
    sys.exit(1)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--worktree", required=True)
    p.add_argument("--base-head", required=True)
    p.add_argument("--master", default="origin/master")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    wt = a.worktree

    try:
        base = git(wt, "rev-parse", "--verify", a.base_head + "^{commit}").stdout.strip()
        master = git(wt, "rev-parse", "--verify", a.master + "^{commit}").stdout.strip()
        orig = git(wt, "rev-parse", "HEAD").stdout.strip()
        branch = git(wt, "branch", "--show-current").stdout.strip()
        dirty = git(wt, "status", "--porcelain", "--untracked-files=no").stdout.strip()
        merging = git(wt, "rev-parse", "-q", "--verify", "MERGE_HEAD", ok=(0, 1)).returncode == 0
    except RuntimeError as e:
        print("bad input: " + str(e))
        sys.exit(2)
    if dirty:
        print("bad input: the worktree has uncommitted changes")
        sys.exit(2)
    if merging:
        print("bad input: a merge is already in progress")
        sys.exit(2)

    need1 = not is_ancestor(wt, base, orig)
    need2 = not is_ancestor(wt, master, orig)
    print("branch %s at %s; base head %s; %s %s" % (branch, orig[:9], base[:9], a.master, master[:9]))
    print("step 1 merge the base head into the branch: %s" % ("needed" if need1 else "skipped, already contained"))
    print("step 2 merge %s with the squash-aware tree: %s" % (a.master, "needed" if need2 else "skipped, already contained"))

    if need1:
        t1, f1 = merge_tree(wt, base, "HEAD")
        print("step 1 merge-tree: %s" % ("clean" if t1 else "CONFLICTS in " + ", ".join(f1)))
        if not t1:
            fail("merging the base's head conflicts in: %s. Resolve by hand; nothing changed." % ", ".join(f1))

    if a.dry_run:
        if need2:
            t2, f2 = merge_tree(wt, "--merge-base=" + base, master, "HEAD")
            label = "step 2 merge-tree"
            if need1:
                label += " (approximate: HEAD does not yet hold the base head)"
            if not t2:
                print("%s: CONFLICTS in %s" % (label, ", ".join(f2)))
                sys.exit(1)
            print("%s: clean, tree %s" % (label, t2))
        print("dry run: nothing changed")
        return

    def restore(why):
        subprocess.run(["git", "-C", wt, "merge", "--abort"], capture_output=True)
        git(wt, "reset", "--hard", orig)
        fail(why + " Worktree restored to %s." % orig[:9])

    def run(*args):
        return subprocess.run(["git", "-C", wt, *args], capture_output=True, text=True, encoding="utf-8", errors="replace")

    try:
        if need1:
            r = run("merge", "--no-ff", "-m", "Merge the base PR's final head into %s" % branch, base)
            if r.returncode != 0:
                restore("step 1 merge failed: " + (r.stderr or r.stdout).strip())
            print("step 1 done: %s" % git(wt, "rev-parse", "--short", "HEAD").stdout.strip())

        if not is_ancestor(wt, master, "HEAD"):
            tree, files = merge_tree(wt, "--merge-base=" + base, master, "HEAD")
            if not tree:
                restore("merging %s conflicts beyond the squash in: %s." % (a.master, ", ".join(files)))
            run("merge", "--no-commit", "--no-ff", master)
            if git(wt, "rev-parse", "-q", "--verify", "MERGE_HEAD", ok=(0, 1)).returncode != 0:
                restore("git merge --no-commit did not start a merge.")
            git(wt, "read-tree", "--reset", "-u", tree)
            r = run("commit", "--no-edit")
            if r.returncode != 0:
                restore("commit failed (hook or signing): " + (r.stderr or r.stdout).strip())
            got = git(wt, "rev-parse", "HEAD^{tree}").stdout.strip()
            if got != tree:
                restore("committed tree %s differs from computed %s." % (got[:9], tree[:9]))
            print("step 2 done: %s, tree %s" % (git(wt, "rev-parse", "--short", "HEAD").stdout.strip(), tree[:9]))
    except RuntimeError as e:
        restore(str(e))
    print("restacked. Not pushed: the keeper pushes.")


if __name__ == "__main__":
    main()
