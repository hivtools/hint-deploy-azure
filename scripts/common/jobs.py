import subprocess
import time

from .az import DeployError, az, require_executable

POLL_SECONDS = 10
FINISHED = {"Succeeded", "Failed", "Stopped", "Degraded"}


def run_job(resource_group, job_name, container_name, timeout=1800):
    """Start a manual Container Apps job and wait for it to finish."""
    print(f"Starting {job_name}")
    execution = az(
        "containerapp",
        "job",
        "start",
        "-n",
        job_name,
        "-g",
        resource_group,
        "--query",
        "name",
        "-o",
        "tsv",
        capture=True,
    )
    print(f"Waiting for {execution}", end="", flush=True)
    deadline = time.monotonic() + timeout
    status = None
    while time.monotonic() < deadline:
        status = az(
            "containerapp",
            "job",
            "execution",
            "show",
            "-n",
            job_name,
            "-g",
            resource_group,
            "--job-execution-name",
            execution,
            "--query",
            "properties.status",
            "-o",
            "tsv",
            capture=True,
        )
        if status in FINISHED:
            break
        print(".", end="", flush=True)
        time.sleep(POLL_SECONDS)
    print()

    if status == "Succeeded":
        print(f"{job_name} succeeded")
        return
    print_job_logs(resource_group, job_name, execution, container_name)
    if status in FINISHED:
        raise DeployError(f"{job_name} execution {execution} finished with status {status}")
    raise DeployError(
        f"{job_name} execution {execution} did not finish within {timeout}s (status {status})"
    )


def print_job_logs(resource_group, job_name, execution, container_name):
    """Best effort: logs are only available from az while the replica still exists."""
    command = [
        require_executable("az"),
        "containerapp",
        "job",
        "logs",
        "show",
        "-n",
        job_name,
        "-g",
        resource_group,
        "--execution",
        execution,
        "--container",
        container_name,
        "--format",
        "text",
        "--tail",
        "100",
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode == 0 and result.stdout.strip():
        print(result.stdout)
    else:
        print(
            "Couldn't fetch the logs from the replica. Find them in the naomiLogs "
            f"Log Analytics workspace, table ContainerAppConsoleLogs, for job {job_name}"
        )


def run_db_migration(config):
    run_job(
        config["resourceGroup"],
        f"{config['prefix']}-db-migrate-job",
        container_name="hint-db-migrate",
    )
