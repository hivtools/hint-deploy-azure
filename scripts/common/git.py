import shlex
import shutil
import subprocess

from .az import ROOT


def git(*args, check=True):
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=check
    )


def available():
    return shutil.which("git") is not None and git("rev-parse", "--git-dir", check=False).returncode == 0


def branch():
    return git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()


def upstream():
    result = git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", check=False)
    return result.stdout.strip() if result.returncode == 0 else None


def warn_if_stale():
    """Warn before a rollout if the lock file we're about to use may be out of date."""
    if not available():
        return
    current = branch()
    if current != "main":
        print(f"Warning: you're on branch '{current}', not main")
    tracking = upstream()
    if tracking is None:
        return
    if git("fetch", "--quiet", check=False).returncode != 0:
        print("Warning: git fetch failed, can't check if this branch is up to date")
        return
    behind = int(git("rev-list", "--count", f"HEAD..{tracking}").stdout.strip())
    if behind:
        print(
            f"Warning: '{current}' is {behind} commit(s) behind {tracking}, "
            "so config/images.lock.json may be out of date. Consider pulling first"
        )


def commit_and_push(paths, message, ask, yes=False, push=True):
    """Offer to commit just `paths` and push. `ask(prompt) -> bool` asks the user."""
    relative = [str(path.relative_to(ROOT)) for path in paths]
    commit_command = ["git", "commit", "-m", message, "--", *relative]
    if not available():
        return
    if not git("status", "--porcelain", "--", *relative).stdout.strip():
        return

    current = branch()
    tracking = upstream()
    push_command = ["git", "push"] if tracking else ["git", "push", "-u", "origin", current]
    print(f"\nBranch: {current}" + (f" (tracking {tracking})" if tracking else " (no upstream)"))
    print(f"Files: {', '.join(relative)}")
    print("Message:\n  " + message.replace("\n", "\n  "))

    if yes or ask(f"Commit to '{current}'?"):
        git("add", "--", *relative)
        git(*commit_command[1:])
        print(f"Committed {git('rev-parse', '--short', 'HEAD').stdout.strip()}")
        if push and (yes or ask(f"Push to {tracking or 'origin'}?")):
            result = git(*push_command[1:], check=False)
            if result.returncode == 0:
                print("Pushed")
                return
            print(f"Push failed:\n{result.stderr.strip()}")
        print("\nTo push later run:\n  " + shlex.join(push_command))
        return

    print(
        "\nTo record this deploy, run:\n  "
        + shlex.join(["git", "add", "--", *relative])
        + "\n  "
        + shlex.join(commit_command)
        + "\n  "
        + shlex.join(push_command)
    )
