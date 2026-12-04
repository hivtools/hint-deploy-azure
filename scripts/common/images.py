"""The images we deploy, and the lock file that pins each environment to digests."""

import json
from datetime import datetime, timezone

from .az import ROOT, DeployError

LOCK_FILE = ROOT / "config" / "images.lock.json"

# Image key in the lock file -> repository
IMAGES = {
    "hint": "ghcr.io/hivtools/hint",
    "hintr": "ghcr.io/hivtools/hintr",
    "hintrWorker": "ghcr.io/hivtools/hintr-worker",
    "hintDbMigrate": "ghcr.io/hivtools/hint-db-migrate",
}

# Component in environments.json "images" -> the images that share its tag
COMPONENTS = {
    "hint": ["hint"],
    "hintr": ["hintr", "hintrWorker"],
    "hintDb": ["hintDbMigrate"],
}


def component_of(image_key):
    return next(c for c, keys in COMPONENTS.items() if image_key in keys)


def configured_tag(config, image_key):
    return config["images"][component_of(image_key)]


def image_ref(entry):
    return f"{entry['image']}@{entry['digest']}"


def short_digest(digest):
    return digest.removeprefix("sha256:")[:12] if digest else "-"


def short_revision(revision):
    return revision[:7] if revision else "-"


def lock_entry(image_key, tag, digest, revision):
    return {
        "image": IMAGES[image_key],
        "tag": tag,
        "digest": digest,
        "revision": revision,
        "resolvedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def load_lock():
    if not LOCK_FILE.exists():
        return {}
    return json.loads(LOCK_FILE.read_text())


def save_lock(lock):
    LOCK_FILE.write_text(json.dumps(lock, indent=4) + "\n")


def locked_images(env):
    """The lock entries for an environment. Errors if any image is missing."""
    entries = load_lock().get(env, {})
    missing = [key for key in IMAGES if key not in entries]
    if missing:
        raise DeployError(
            f"No pinned digest for {', '.join(missing)} in {env}. "
            f"Run `./main.py --env {env} update-images` first"
        )
    return entries
