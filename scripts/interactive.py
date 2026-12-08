import argparse

from .commands.deploy import available_targets
from .common.environment import environment_names, set_env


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


def confirm(prompt):
    return input(f"{prompt} [y/N]: ").strip().lower() in ("y", "yes")


def prompt_for_args():
    """Walk the user through choosing what to run, returns (config, args)."""
    env = choose("Which environment?", [(name, name) for name in environment_names()])
    # Validate now so we don't ask more questions for an environment that can't deploy
    config = set_env(env)

    command = choose(
        "What do you want to do?",
        [
            ("deploy", "deploy: deploy bicep stacks"),
            (
                "update-hintr",
                "update-hintr: update hintr and workers to the latest image for their tag",
            ),
        ],
    )

    args = argparse.Namespace(
        env=env, command=command, target=None, debug=False
    )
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
        summary = command

    print(f"\nAbout to run on {env.upper()}:\n  {summary}")
    if not confirm("Continue?"):
        return config, None
    return config, args
