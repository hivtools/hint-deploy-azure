"""
Deploy and manage hint on Azure.

Run with no arguments to be walked through the options, or pass them directly:
    python main.py --env production deploy all
    python main.py --env staging deploy containers
    python main.py --env production update-hintr
"""

import argparse
import subprocess
import sys

from .commands.deploy import TARGETS, deploy_stack, stacks_for_target
from .commands.update_hintr import update_hintr
from .common.az import DeployError
from .common.azure_login import azure_login
from .common.environment import set_env
from .common.secret_env import fetch_and_set_secret_env
from .interactive import prompt_for_args


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--env", required=True, help="Environment from config/environments.json"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    deploy = commands.add_parser("deploy", help="Deploy one or more bicep stacks")
    deploy.add_argument("target", choices=TARGETS)
    deploy.add_argument(
        "--debug", action="store_true", help="Pass --verbose --debug to az"
    )

    commands.add_parser(
        "update-hintr",
        help="Update hintr and workers to the latest image for their tag",
    )

    return parser.parse_args(argv)


def run(config, args):
    if args.command == "deploy":
        secret_keys_to_fetch = config["env"].values()
        fetch_and_set_secret_env(*secret_keys_to_fetch)
        azure_login(config)
        for stack in stacks_for_target(args.target, config):
            deploy_stack(stack, config, args.debug)
    elif args.command == "update-hintr":
        fetch_and_set_secret_env("AVENIR_NM_DB_PASSWORD")
        azure_login(config)
        update_hintr(config)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        if argv:
            args = parse_args(argv)
            config = set_env(args.env)
        else:
            config, args = prompt_for_args()
            if args is None:
                print("Cancelled")
                return 0
        run(config, args)
    except KeyboardInterrupt:
        print("\nCancelled")
        return 130
    except DeployError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as e:
        print(f"Error: command failed with exit code {e.returncode}", file=sys.stderr)
        return e.returncode
    return 0
