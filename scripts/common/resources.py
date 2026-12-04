"""The Azure resources that run each image: read what they run, point them at a
new image and tag them with where it came from."""

import json
import subprocess

from .az import ROOT, DeployError, az, require_executable

WORKERS_FILE = ROOT / "config" / "workers.json"

# Tag keys set on each resource, by the CLI and by bicep (see containers.bicep)
TAG_KEYS = ("image-tag", "image-digest", "image-revision")


def image_tags(entry):
    return {
        "image-tag": entry["tag"],
        "image-digest": entry["digest"],
        "image-revision": entry["revision"] or "unknown",
    }


class Resource:
    PROVIDERS = {
        "containerapp": "Microsoft.App/containerApps",
        "job": "Microsoft.App/jobs",
        "webapp": "Microsoft.Web/sites",
    }

    def __init__(self, config, kind, name, image_key):
        self.kind = kind
        self.name = name
        self.image_key = image_key
        self.resource_group = config["resourceGroup"]
        self.id = (
            f"/subscriptions/{config['subscriptionId']}/resourceGroups/{self.resource_group}"
            f"/providers/{self.PROVIDERS[kind]}/{name}"
        )

    def __repr__(self):
        return self.name

    def image(self):
        """The image this resource runs, or None if it doesn't exist yet."""
        if self.kind == "containerapp":
            command = ["containerapp", "show", "--query", "properties.template.containers[0].image"]
        elif self.kind == "job":
            command = ["containerapp", "job", "show", "--query", "properties.template.containers[0].image"]
        else:
            command = ["webapp", "config", "show", "--query", "linuxFxVersion"]
        result = subprocess.run(
            [require_executable("az"), *command, "-n", self.name, "-g", self.resource_group, "-o", "tsv"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            if "ResourceNotFound" in result.stderr or "was not found" in result.stderr:
                return None
            raise DeployError(f"Can't read the image of {self.name}:\n{result.stderr.strip()}")
        image = result.stdout.strip()
        return image.removeprefix("DOCKER|") if self.kind == "webapp" else image

    def set_image(self, ref):
        print(f"Updating {self.name} to {ref}")
        if self.kind == "containerapp":
            az("containerapp", "update", "-n", self.name, "-g", self.resource_group, "--image", ref, "-o", "none")
        elif self.kind == "job":
            az("containerapp", "job", "update", "-n", self.name, "-g", self.resource_group, "--image", ref, "-o", "none")
        else:
            az(
                "webapp", "config", "container", "set",
                "-n", self.name, "-g", self.resource_group,
                "--container-image-name", ref,
                "-o", "none",
            )

    def tag(self, entry):
        """Merge the image tags into the resource's tags, leaving its other tags alone."""
        tags = [f"{key}={value}" for key, value in image_tags(entry).items()]
        az("tag", "update", "--resource-id", self.id, "--operation", "Merge", "--tags", *tags, "-o", "none")


def worker_names():
    return list(json.loads(WORKERS_FILE.read_text())["workers"])


def hint_web_app(config):
    return Resource(config, "webapp", f"{config['prefix']}-naomi", "hint")


def migration_job(config):
    return Resource(config, "job", f"{config['prefix']}-db-migrate-job", "hintDbMigrate")


def resources(config):
    """Every resource that runs one of our images. Names match params/containers.bicepparam."""
    prefix = config["prefix"]
    return [
        migration_job(config),
        Resource(config, "containerapp", f"{prefix}-hintr", "hintr"),
        *(
            Resource(config, "job", f"{prefix}-hintr-{worker}-job", "hintrWorker")
            for worker in worker_names()
        ),
        hint_web_app(config),
    ]


def live_images(config):
    """[(resource, image it runs or None if not deployed)] for every resource."""
    return [(resource, resource.image()) for resource in resources(config)]
