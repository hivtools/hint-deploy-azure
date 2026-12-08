"""Release: resolve image tags to digests and roll them out without bicep.

Bicep reads the same lock file this writes, so a later `deploy containers`
sets exactly what this rolled out.
"""

import json
import time
import urllib.error
import urllib.request

from ..common import git
from ..common.az import DeployError, az
from ..common.environment import ENVIRONMENTS_FILE
from ..common.images import (
    COMPONENTS,
    IMAGES,
    LOCK_FILE,
    component_of,
    image_ref,
    load_lock,
    lock_entry,
    locked_images,
    save_lock,
    short_digest,
    short_revision,
)
from ..common.jobs import run_db_migration
from ..common.prompt import confirm, print_table
from ..common.registry import resolve
from ..common.resources import hint_web_app, live_images, migration_job

# Value of a bare `--hint` flag: use the tag configured in environments.json
CONFIGURED = "<configured>"

HINT_START_TIMEOUT = 600
POLL_SECONDS = 10


def describe_live(ref):
    if ref is None:
        return "not deployed"
    if "@" in ref:
        return short_digest(ref.split("@", 1)[1])
    return f"tag {ref.rsplit(':', 1)[-1]}"


def summarise_live(refs):
    shown = {describe_live(ref) for ref in refs}
    return shown.pop() if len(shown) == 1 else "mixed"


def resolve_targets(config, env, requested):
    """Lock entries to deploy. Components not requested keep their locked entry.

    Returns (targets, tags to write back to environments.json)."""
    lock_env = load_lock().get(env, {})
    targets, new_tags = {}, {}
    for component, keys in COMPONENTS.items():
        configured = config["images"][component]
        if component in requested:
            tag = requested[component]
            if tag == CONFIGURED:
                tag = configured
            if tag != configured:
                new_tags[component] = tag
        elif all(key in lock_env for key in keys):
            targets.update({key: lock_env[key] for key in keys})
            continue
        else:
            # Not pinned yet, e.g. a new environment: pin the configured tag
            tag = configured
        for key in keys:
            print(f"Resolving {IMAGES[key]}:{tag}")
            digest, revision = resolve(IMAGES[key], tag)
            old = lock_env.get(key)
            if old and old["tag"] == tag and old["digest"] == digest:
                # Unchanged: keep the old entry so the lock file doesn't churn
                targets[key] = old
            else:
                targets[key] = lock_entry(key, tag, digest, revision)
    return targets, new_tags


def check_hintr_revisions(targets):
    hintr, worker = targets["hintr"]["revision"], targets["hintrWorker"]["revision"]
    if hintr and worker and hintr != worker:
        raise DeployError(
            f"hintr is built from {short_revision(hintr)} but hintr-worker from "
            f"{short_revision(worker)}. The worker build is probably still running, "
            "try again once it has finished"
        )
    if not (hintr and worker):
        print(
            "Warning: can't tell which commit hintr and hintr-worker were built from, "
            "so can't check they match"
        )


def hint_version(base_url):
    """What hint reports at /meta/version: ("commit", sha), ("no-endpoint", None)
    for a hint built before it had the endpoint, or ("down", reason)."""
    url = base_url.rstrip("/") + "/meta/version"
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return "commit", json.load(response)["data"]["commit"]
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return "no-endpoint", None
        return "down", f"HTTP {e.code}"
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError) as e:
        return "down", str(e)


def wait_for_hint(config, entry):
    """Wait until hint serves the commit we deployed. A 200 alone can't tell the
    new container from the old one, which App Service may still be serving."""
    url = config["applicationUrl"]
    expected = entry["revision"]
    which = f"hint {short_revision(expected)}" if expected else "hint"
    print(f"Waiting for {which} to be serving at {url}", end="", flush=True)
    deadline = time.monotonic() + HINT_START_TIMEOUT
    last = None
    while time.monotonic() < deadline:
        state, value = hint_version(url)
        if state == "commit" and expected and value == expected:
            print(f"\nhint {short_revision(expected)} is up")
            return
        if state == "no-endpoint" or (state == "commit" and not expected):
            print(
                "\nhint is responding, but can't confirm the new version is the one serving: "
                + (
                    "this hint doesn't report its version (/meta/version, added in hint#1270)"
                    if state == "no-endpoint"
                    else "the image doesn't record which commit it was built from"
                )
            )
            return
        if state == "commit":
            last = f"still serving {short_revision(value)}"
        else:
            last = f"not responding ({value})"
        print(".", end="", flush=True)
        time.sleep(POLL_SECONDS)
    print(
        f"\nWarning: hint {short_revision(expected)} wasn't serving at {url} within "
        f"{HINT_START_TIMEOUT}s, it was {last}. Check its logs: az webapp log tail "
        f"-g {config['resourceGroup']} -n {config['prefix']}-naomi"
    )


class ImagePlan:
    """What deploying `targets` (lock entries for each image) would change."""

    def __init__(self, config, env, targets, new_tags=None):
        self.env = env
        self.targets = targets
        self.new_tags = new_tags or {}
        self.old_lock = load_lock().get(env, {})
        self.live = live_images(config)
        # Resources that run a different image than their target. Not-deployed ones are created by bicep
        self.changes = [
            (resource, targets[resource.image_key])
            for resource, ref in self.live
            if ref is not None and ref != image_ref(targets[resource.image_key])
        ]
        lock_changed = {key for key in IMAGES if self.old_lock.get(key) != targets[key]}
        self.changed_keys = lock_changed | {resource.image_key for resource, _ in self.changes}

    @property
    def nothing_to_do(self):
        return not self.changed_keys and not self.new_tags

    def changing(self, image_key):
        return any(resource.image_key == image_key for resource, _ in self.changes)

    def show(self):
        print(f"\nImages for {self.env.upper()}:")
        rows = []
        for key in IMAGES:
            refs = [ref for resource, ref in self.live if resource.image_key == key]
            entry = self.targets[key]
            rows.append(
                [
                    key,
                    entry["tag"],
                    summarise_live(refs),
                    short_digest(entry["digest"]),
                    short_revision(entry["revision"]),
                    "update" if self.changing(key) else "-",
                ]
            )
        print_table(["image", "tag", "running", "new", "commit", "action"], rows)
        not_deployed = [resource.name for resource, ref in self.live if ref is None]
        if not_deployed:
            print(f"\nNot deployed yet: {', '.join(not_deployed)}")
        if self.changes:
            print(f"\nWill update: {', '.join(resource.name for resource, _ in self.changes)}")

    def changes_for(self, *image_keys):
        return [(resource, entry) for resource, entry in self.changes if resource.image_key in image_keys]


def update_resources(changes):
    for resource, entry in changes:
        resource.set_image(image_ref(entry))
        resource.tag(entry)


def migrate_first(config, plan):
    """Run the DB migration, on its new image, before hint changes. It runs whenever
    hint or hint-db-migrate changes. Returns whether it ran (the job may not exist yet)."""
    if not (plan.changing("hint") or plan.changing("hintDbMigrate")):
        return False
    if migration_job(config).image() is None:
        print("The DB migration job isn't deployed yet, skipping the migration")
        return False
    update_resources(plan.changes_for("hintDbMigrate"))
    run_db_migration(config)
    return True


def rollout(config, plan, stop_hint=False):
    """Point resources at their new images in a safe order: the DB migration
    first (and every time hint changes), then hintr and its workers, then hint."""
    hint_changes = plan.changes_for("hint")
    web_app = hint_web_app(config)
    stopped = False
    try:
        if stop_hint and hint_changes:
            print(f"Stopping {web_app.name}")
            az("webapp", "stop", "-n", web_app.name, "-g", web_app.resource_group)
            stopped = True
        migrate_first(config, plan)
        update_resources(plan.changes_for("hintr", "hintrWorker"))
        update_resources(hint_changes)
    finally:
        if stopped:
            print(f"Starting {web_app.name}")
            az("webapp", "start", "-n", web_app.name, "-g", web_app.resource_group)
    if hint_changes:
        wait_for_hint(config, plan.targets["hint"])


def describe_entry(entry):
    """e.g. main@5a18156 (the commit), or main@1dbd4b9a0a89 (the digest) if the commit is unknown."""
    if entry["revision"]:
        return f"{entry['tag']}@{short_revision(entry['revision'])}"
    return f"{entry['tag']}@{short_digest(entry['digest'])}"


def commit_message(env, old_lock, targets, changed_keys):
    components = [c for c in COMPONENTS if any(key in changed_keys for key in COMPONENTS[c])]
    summary = ", ".join(f"{c} {describe_entry(targets[COMPONENTS[c][0]])}" for c in components)
    lines = [f"Deploy {env}: {summary}", ""]
    for key in IMAGES:
        if key in changed_keys:
            old = old_lock.get(key)
            new = targets[key]
            lines.append(
                f"{key}: {short_digest(old['digest']) if old else 'unpinned'} -> "
                f"{short_digest(new['digest'])} ({new['tag']}, commit {short_revision(new['revision'])})"
            )
    return "\n".join(lines)


def write_lock(plan):
    """Pin the plan's images in the lock file (and new tags in environments.json).
    Returns the files that changed."""
    changed_files = []
    lock = load_lock()
    if lock.get(plan.env) != plan.targets:
        lock[plan.env] = {key: plan.targets[key] for key in IMAGES}
        save_lock(lock)
        changed_files.append(LOCK_FILE)
    if plan.new_tags:
        environments = json.loads(ENVIRONMENTS_FILE.read_text())
        environments[plan.env]["images"].update(plan.new_tags)
        ENVIRONMENTS_FILE.write_text(json.dumps(environments, indent=4) + "\n")
        changed_files.append(ENVIRONMENTS_FILE)
    return changed_files


def offer_commit(plan, changed_files, yes, push):
    if changed_files:
        git.commit_and_push(
            changed_files,
            commit_message(plan.env, plan.old_lock, plan.targets, plan.changed_keys),
            ask=confirm,
            yes=yes,
            push=push,
        )


def update_images(config, env, requested, from_lock=False, stop_hint=False, yes=False, push=True):
    """requested: component -> tag (or CONFIGURED). Empty means every component."""
    git.warn_if_stale()
    if from_lock:
        targets, new_tags = dict(locked_images(env)), {}
    else:
        targets, new_tags = resolve_targets(config, env, requested or dict.fromkeys(COMPONENTS, CONFIGURED))
    check_hintr_revisions(targets)

    plan = ImagePlan(config, env, targets, new_tags)
    plan.show()
    if plan.nothing_to_do:
        print(f"\nNothing to do, {env} already runs these images")
        return
    if not (yes or confirm("Continue?")):
        print("Cancelled")
        return

    try:
        rollout(config, plan, stop_hint)
    except BaseException:  # including Ctrl-C part way through
        print(
            "\nThe rollout stopped part way, the lock file has not been updated. "
            f"Run `./main.py --env {env} status` to see what's running, fix the problem "
            "and re-run the same command: anything already updated is skipped"
        )
        raise

    changed_files = write_lock(plan)
    print(f"\n{env} is updated")
    offer_commit(plan, changed_files, yes, push)


def status(config, env):
    lock_env = load_lock().get(env, {})
    live = live_images(config)
    rows, notes = [], []
    for key in IMAGES:
        tag = config["images"][component_of(key)]
        entry = lock_env.get(key)
        refs = [ref for resource, ref in live if resource.image_key == key]
        try:
            upstream, _ = resolve(IMAGES[key], tag, with_revision=False)
        except DeployError:
            upstream = None

        if entry is None:
            state = "not pinned"
        elif entry["tag"] != tag:
            state = f"lock has tag {entry['tag']}"
        elif any(ref is not None and ref != image_ref(entry) for ref in refs):
            state = "running differs from lock"
        elif upstream is None:
            state = "tag missing in registry"
        elif upstream != entry["digest"]:
            state = "new build available"
        else:
            state = "up to date"
        rows.append(
            [
                key,
                tag,
                short_digest(entry["digest"]) if entry else "-",
                short_revision(entry["revision"]) if entry else "-",
                summarise_live(refs),
                entry["resolvedAt"] if entry else "-",
                state,
            ]
        )
        if entry and state == "running differs from lock":
            notes.append(key)
    print(f"Images for {env.upper()}:")
    print_table(["image", "tag", "pinned", "commit", "running", "pinned at", "state"], rows)
    if notes:
        print(
            "\nWhat's running differs from the lock file. Run `update-images --from-lock` "
            "to roll out the lock, or `update-images` to resolve the tags again"
        )
