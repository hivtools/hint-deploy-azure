import json

from ..common.az import ROOT, DeployError, az
from ..common.images import COMPONENTS, load_lock
from ..common.jobs import run_db_migration
from ..common.prompt import confirm
from .update_images import (
    CONFIGURED,
    ImagePlan,
    check_hintr_revisions,
    migrate_first,
    offer_commit,
    resolve_targets,
    wait_for_hint,
    write_lock,
)

# Param files are shared between environments, they read HINT_ENV to pick
# their values from environments.json
PARAMS_DIR = ROOT / "params"

# stack -> (deployment stack name, environments.json key for its resource group)
STACKS = {
    "network": ("network-stack", "resourceGroup"),
    "storage": ("storage-stack", "resourceGroup"),
    "app_environment": ("environment-stack", "resourceGroup"),
    "containers": ("containers-stack", "resourceGroup"),
    "backup": ("backup-stack", "backupResourceGroup"),
    "observability": ("observability-stack", "observabilityResourceGroup"),
}

# Deployed at subscription scope, before any stack, since stacks need their
# resource group to exist already
RESOURCE_GROUPS = "resource_groups"

TARGETS = {
    "all": [
        RESOURCE_GROUPS,
        "network",
        "storage",
        "app_environment",
        "containers",
        "backup",
    ],
    "infrastructure": [RESOURCE_GROUPS, "network", "storage", "app_environment"],
    RESOURCE_GROUPS: [RESOURCE_GROUPS],
    **{stack: [stack] for stack in STACKS},
}


def params_file(stack):
    return str((PARAMS_DIR / f"{stack}.bicepparam").relative_to(ROOT))


def stack_enabled(stack, config):
    if stack == RESOURCE_GROUPS:
        return True
    # A null resource group in environments.json means the stack isn't used in that environment
    return config.get(STACKS[stack][1]) is not None


def stacks_for_target(target, config):
    stacks = TARGETS[target]
    if len(stacks) > 1:
        # Skip stacks this environment doesn't deploy, e.g. backup and observability for staging
        stacks = [stack for stack in stacks if stack_enabled(stack, config)]
    return stacks


def available_targets(config):
    """Targets this environment can deploy, mapped to the stacks they would run."""
    targets = {}
    for target in TARGETS:
        stacks = stacks_for_target(target, config)
        if all(stack_enabled(stack, config) for stack in stacks):
            targets[target] = stacks
    return targets


def deploy_resource_groups(config, debug=False):
    params = build_params(RESOURCE_GROUPS)
    print(f"Creating resource groups {', '.join(params['resourceGroupNames'])}")
    # A plain deployment rather than a stack: a subscription stack with deny
    # settings would put a deny assignment on each whole resource group
    az(
        "deployment",
        "sub",
        "create",
        *(["--verbose", "--debug"] if debug else []),
        "--name",
        f"{config['prefix']}-resource-groups",
        "--location",
        params["location"],
        "--template-file",
        f"bicep/{RESOURCE_GROUPS}.bicep",
        "--parameters",
        params_file(RESOURCE_GROUPS),
    )


def deploy_stack(stack, config, debug=False, image_plan=None):
    if stack == RESOURCE_GROUPS:
        deploy_resource_groups(config, debug)
        return
    stack_name, resource_group_key = STACKS[stack]
    if not stack_enabled(stack, config):
        raise DeployError(
            f"Stack '{stack}' is not deployed for this environment (no '{resource_group_key}' set)"
        )
    resource_group = config[resource_group_key]

    migrated = False
    if stack == "containers":
        # Bicep reads the images from the lock file, so it is written before the stack. The
        # migration runs first, so hint never starts on a schema that hasn't been migrated
        migrated = migrate_first(config, image_plan)
        changed_files = write_lock(image_plan)

    print(f"Deploying {stack_name} to {resource_group}")
    az(
        "stack",
        "group",
        "create",
        *(["--verbose", "--debug"] if debug else []),
        "--name",
        stack_name,
        "--resource-group",
        resource_group,
        "--template-file",
        f"bicep/{stack}.bicep",
        "--parameters",
        params_file(stack),
        "--action-on-unmanage",
        "detachAll",
        "--deny-settings-mode",
        "denyDelete",
    )
    if stack == "containers":
        # Also creates the schema of a new environment, whose job the stack has just created
        if not migrated:
            run_db_migration(config)
        if image_plan.changing("hint"):
            wait_for_hint(config, image_plan.targets["hint"])
        offer_commit(image_plan, changed_files, image_plan.yes, image_plan.push)


def build_params(stack):
    output = az(
        "bicep", "build-params", "--file", params_file(stack), "--stdout", capture=True
    )
    parameters = json.loads(json.loads(output)["parametersJson"])["parameters"]
    return {name: param.get("value") for name, param in parameters.items()}


def plan_container_images(config, env, yes=False, push=True):
    """Before a containers deploy: work out the images bicep will deploy, show any that
    would change and ask. Returns the plan, or None if the user cancels.

    The images come from the lock file. A component whose tag in environments.json
    differs from the lock (or isn't pinned yet) is resolved again, so a deploy picks up
    a tag you've changed, but never a newer build of a tag you haven't."""
    old_lock = load_lock().get(env, {})
    retag = {
        component: CONFIGURED
        for component, keys in COMPONENTS.items()
        if any(key not in old_lock or old_lock[key]["tag"] != config["images"][component] for key in keys)
    }
    targets, _ = resolve_targets(config, env, retag)
    plan = ImagePlan(config, env, targets)
    plan.yes, plan.push = yes, push
    if not plan.changed_keys:
        print(f"Images: no change, {env} keeps the images it runs")
        return plan

    if "hintr" in plan.changed_keys or "hintrWorker" in plan.changed_keys:
        check_hintr_revisions(targets)
    plan.show()
    print(
        "\nThis deploy will change these images along with the stack. The DB migration runs "
        "first if hint or hint-db-migrate changes"
    )
    if not (yes or confirm("Deploy these images?")):
        return None
    return plan
