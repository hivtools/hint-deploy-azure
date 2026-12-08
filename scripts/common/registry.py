"""Resolve image tags to digests with the registry API, so docker isn't needed.

Only anonymous access to public ghcr.io images is supported.
"""

import json
import urllib.error
import urllib.parse
import urllib.request

from .az import DeployError

INDEX_TYPES = [
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
]
MANIFEST_TYPES = [
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
]
REVISION_LABEL = "org.opencontainers.image.revision"


class Registry:
    def __init__(self, image):
        host, repository = image.split("/", 1)
        if host != "ghcr.io":
            raise DeployError(f"Only ghcr.io images are supported, not {image}")
        self.image = image
        self.base = f"https://{host}/v2/{repository}"
        query = urllib.parse.urlencode({"scope": f"repository:{repository}:pull"})
        self.token = self._json(f"https://{host}/token?{query}", auth=False)["token"]

    def _open(self, url, accept=None, method="GET", auth=True):
        headers = {}
        if auth:
            headers["Authorization"] = f"Bearer {self.token}"
        if accept:
            headers["Accept"] = ", ".join(accept)
        request = urllib.request.Request(url, headers=headers, method=method)
        try:
            return urllib.request.urlopen(request, timeout=30)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise DeployError(f"Registry request {url} failed with HTTP {e.code}")
        except urllib.error.URLError as e:
            raise DeployError(f"Can't reach registry for {self.image}: {e.reason}")

    def _json(self, url, accept=None, auth=True):
        response = self._open(url, accept, auth=auth)
        if response is None:
            raise DeployError(f"Not found: {url}")
        with response:
            return json.load(response)

    def digest(self, reference):
        """Digest of the tag or digest's top-level manifest (the index for
        multi-platform images), or None if it doesn't exist."""
        response = self._open(
            f"{self.base}/manifests/{reference}", INDEX_TYPES + MANIFEST_TYPES, method="HEAD"
        )
        if response is None:
            return None
        with response:
            return response.headers["Docker-Content-Digest"]

    def revision(self, digest):
        """Git commit the image was built from: the OCI revision label if set,
        otherwise the buildx provenance attestation. None if neither is there."""
        top = self._json(f"{self.base}/manifests/{digest}", INDEX_TYPES + MANIFEST_TYPES)
        manifests = top.get("manifests")
        if manifests is None:
            image_manifest = top
        else:
            platform = next(
                (
                    m
                    for m in manifests
                    if m.get("platform", {}).get("os") == "linux"
                    and m.get("platform", {}).get("architecture") == "amd64"
                ),
                None,
            )
            if platform is None:
                return None
            image_manifest = self._json(f"{self.base}/manifests/{platform['digest']}", MANIFEST_TYPES)

        config = self._json(f"{self.base}/blobs/{image_manifest['config']['digest']}")
        labels = config.get("config", {}).get("Labels") or {}
        if labels.get(REVISION_LABEL):
            return labels[REVISION_LABEL]
        return self._provenance_revision(manifests or [])

    def _provenance_revision(self, manifests):
        attestation = next(
            (
                m
                for m in manifests
                if m.get("annotations", {}).get("vnd.docker.reference.type")
                == "attestation-manifest"
            ),
            None,
        )
        if attestation is None:
            return None
        manifest = self._json(f"{self.base}/manifests/{attestation['digest']}", MANIFEST_TYPES)
        for layer in manifest.get("layers", []):
            predicate_type = layer.get("annotations", {}).get("in-toto.io/predicate-type", "")
            if "provenance" not in predicate_type:
                continue
            statement = self._json(f"{self.base}/blobs/{layer['digest']}")
            revision = find_key(statement.get("predicate", {}), "vcs:revision")
            if revision:
                return revision
        return None


def find_key(value, key):
    """Depth-first search of nested dicts/lists for key, the provenance format
    nests the build args differently between buildkit versions."""
    if isinstance(value, dict):
        if isinstance(value.get(key), str):
            return value[key]
        children = value.values()
    elif isinstance(value, list):
        children = value
    else:
        return None
    for child in children:
        found = find_key(child, key)
        if found:
            return found
    return None


def resolve(image, tag, with_revision=True):
    """Resolve a tag (or a sha256: digest, to pin exactly) to (digest, revision)."""
    registry = Registry(image)
    digest = registry.digest(tag)
    if digest is None:
        raise DeployError(f"{image}:{tag} not found in the registry")
    revision = registry.revision(digest) if with_revision else None
    return digest, revision
