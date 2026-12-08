import argparse

from .commands.deploy import available_targets
from .common.environment import environment_names, set_env
from .common.prompt import confirm


def choose(prompt, options):
    """Ask the user to pick from a list of (value, label) options."""
    print(f"\n{prompt}")
    for i, (_, label) in enumerate(options, 1):
        print(f"  {i}) {label}")
    while True:
        answer = input(f"Choose [1-{len(options)}]: ").strip()
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return options[int(answer) - 1][0]
        print("Invalid choice")


def ask_with_default(prompt, default):
    answer = input(f"{prompt} [{default}]: ").strip()
    return answer or default


def choose_update_images(args, config):
    """Fill in the update-images args. Returns a summary of what will run."""
    for flag in ("hint", "hintr", "hint_db"):
        setattr(args, flag, None)
    args.from_lock = args.stop_hint = args.yes = args.no_push = False
    what = choose(
        "Update which images?",
        [
            ("all", "all: every component to the latest build of its configured tag"),
            ("hint", f"hint (configured: {config['images']['hint']})"),
            ("hintr", f"hintr and its workers (configured: {config['images']['hintr']})"),
            ("hint_db", f"hint-db-migrate (configured: {config['images']['hintDb']})"),
            ("from_lock", "from lock: roll out config/images.lock.json as it is"),
        ],
    )
    if what == "all":
        return "update-images"
    if what == "from_lock":
        args.from_lock = True
        return "update-images --from-lock"
    component = {"hint": "hint", "hintr": "hintr", "hint_db": "hintDb"}[what]
    tag = ask_with_default("Tag (a branch name or sha256: digest)", config["images"][component])
    setattr(args, what, tag)
    if what in ("hint", "hint_db"):
        args.stop_hint = confirm("Stop hint while the DB migration runs?")
    flag = what.replace("_", "-")
    return f"update-images --{flag} {tag}" + (" --stop-hint" if args.stop_hint else "")


def prompt_for_args():
    """Walk the user through choosing what to run, returns (config, args)."""
    env = choose("Which environment?", [(name, name) for name in environment_names()])
    # Validate now so we don't ask more questions for an environment that can't deploy
    config = set_env(env)

    command = choose(
        "What do you want to do?",
        [
            ("status", "status: show which images are configured, pinned and running"),
            (
                "update-images",
                "update-images: roll out the latest images for their tags, without bicep",
            ),
            ("deploy", "deploy: deploy bicep stacks"),
        ],
    )

    args = argparse.Namespace(env=env, command=command, target=None, debug=False, yes=False, no_push=False)
    if command == "status":
        # Read only, nothing to confirm
        return config, args
    if command == "deploy":
        targets = available_targets(config)
        args.target = choose(
            "Which stacks?",
            [
                (
                    target,
                    target if stacks == [target] else f"{target} ({', '.join(stacks)})",
                )
                for target, stacks in targets.items()
            ],
        )
        summary = f"deploy {args.target}: {', '.join(targets[args.target])}"
    else:
        summary = choose_update_images(args, config)

    print(f"\nAbout to run on {env.upper()}:\n  {summary}")
    if not confirm("Continue?"):
        return config, None
    return config, args
