"""
Deploy and manage hint on Azure.

Run with no arguments to be walked through the options, or pass them directly:
    python main.py --env production deploy all
    python main.py --env staging deploy containers
    python main.py --env staging status
    python main.py --env staging update-images
    python main.py --env staging update-images --hint my-branch
"""

import argparse
import subprocess
import sys

from .commands.deploy import TARGETS, deploy_stack, plan_container_images, stacks_for_target
from .commands.update_images import CONFIGURED, status, update_images
from .common.az import DeployError
from .common.azure_login import azure_login
from .common.environment import set_env
from .common.secret_env import fetch_and_set_secret_env
from .interactive import prompt_for_args

# update-images flag -> component in environments.json "images"
COMPONENT_FLAGS = {"hint": "hint", "hintr": "hintr", "hint_db": "hintDb"}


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
    deploy.add_argument(
        "--yes",
        action="store_true",
        help="Don't ask before deploying changed images; commit and push the lock file",
    )
    deploy.add_argument(
        "--no-push", action="store_true", help="With --yes, commit but don't push"
    )

    update = commands.add_parser(
        "update-images",
        help="Pin images to the latest digest for their tag and roll them out, without bicep",
        description=(
            "Resolve image tags to digests, roll them out (DB migration, then hintr and its "
            "workers, then hint) and pin them in config/images.lock.json. With no component "
            "flags, every component is updated to its configured tag. Give a component flag "
            "on its own to update just that component to its configured tag, or with a tag "
            "(a branch name, or a sha256: digest) to pin it to that tag in environments.json."
        ),
    )
    for flag, component in COMPONENT_FLAGS.items():
        update.add_argument(
            f"--{flag.replace('_', '-')}",
            dest=flag,
            nargs="?",
            const=CONFIGURED,
            metavar="TAG",
            help=f"Update {component}, to TAG if given",
        )
    update.add_argument(
        "--from-lock",
        action="store_true",
        help="Don't resolve tags, roll out what config/images.lock.json says (e.g. after a git revert)",
    )
    update.add_argument(
        "--stop-hint",
        action="store_true",
        help="Stop the hint web app while the DB migration runs",
    )
    update.add_argument(
        "--yes", action="store_true", help="Don't ask: roll out, commit and push"
    )
    update.add_argument(
        "--no-push", action="store_true", help="With --yes, commit but don't push"
    )

    commands.add_parser(
        "status",
        help="Show the configured, pinned and running image for each component",
    )

    args = parser.parse_args(argv)
    if args.command == "update-images" and args.from_lock and requested_components(args):
        parser.error("--from-lock can't be combined with component flags")
    return args


def requested_components(args):
    return {
        component: getattr(args, flag)
        for flag, component in COMPONENT_FLAGS.items()
        if getattr(args, flag, None) is not None
    }


def run(config, args):
    if args.command == "deploy":
        stacks = stacks_for_target(args.target, config)
        azure_login(config)
        image_plan = None
        if "containers" in stacks:
            # Asked before anything is deployed
            image_plan = plan_container_images(config, args.env, yes=args.yes, push=not args.no_push)
            if image_plan is None:
                print("Cancelled")
                return
        fetch_and_set_secret_env(*config["env"].values())
        for stack in stacks:
            deploy_stack(stack, config, args.debug, image_plan)
    elif args.command == "update-images":
        azure_login(config)
        update_images(
            config,
            args.env,
            requested_components(args),
            from_lock=args.from_lock,
            stop_hint=args.stop_hint,
            yes=args.yes,
            push=not args.no_push,
        )
    elif args.command == "status":
        azure_login(config)
        status(config, args.env)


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
