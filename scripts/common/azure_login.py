import subprocess

from .az import DeployError, az, require_executable

TENANT_ID = "14b292c0-30d6-4933-b442-65f54ff20563"


def current_subscription():
    """The az CLI's current subscription id, or None if not logged in."""
    result = subprocess.run(
        [require_executable("az"), "account", "show", "--query", "id", "-o", "tsv"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def azure_login(config):
    """Log in to Azure if needed and make the environment's subscription current."""
    subscription = config["subscriptionId"]
    current = current_subscription()
    if current is None:
        print("You are not logged in to Azure. Logging in now...")
        az("login", "--tenant", TENANT_ID, "-o", "none")
        print("Azure login successful.")
        current = current_subscription()
    else:
        print("You are already logged in to Azure.")

    if current == subscription:
        return
    result = subprocess.run(
        [require_executable("az"), "account", "set", "--subscription", subscription],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise DeployError(
            f"Can't switch to subscription {subscription}, is it available to your account?\n"
            f"{result.stderr.strip()}"
        )
    name = az("account", "show", "--query", "name", "-o", "tsv", capture=True)
    print(f"Switched az subscription to '{name}' ({subscription})")
