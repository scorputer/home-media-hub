"""Command-line interface: the ``hmh`` command.

Sub-commands
------------
``hmh check``
    Read every device's status from Arlo, save it to history, print a
    report and exit with a code that says how healthy things are.
``hmh history``
    Show stored readings, optionally for one device.
``hmh dump-status``
    Print each device's raw status fields (media links and secrets are
    removed). Useful for discovering fields we don't read yet.
``hmh check-credentials``
    Check the configured email and password for hidden characters
    WITHOUT contacting Arlo (so it can't count as a failed sign-in).

Exit codes (handy for Windows Task Scheduler or scripts)
--------------------------------------------------------
0 = all healthy, 1 = warnings, 2 = critical issues, 3 = error.
"""

import argparse
import json
import sys

from home_media_hub import __version__
from home_media_hub.arlo_adapter import ArloError, ArloStatusSource
from home_media_hub.config import ARLO_PASSWORD_ENV, ConfigError, load_config
from home_media_hub.credentials import credential_problems
from home_media_hub.health import evaluate, worst_severity
from home_media_hub.history import HistoryStore
from home_media_hub.models import Severity
from home_media_hub.report import format_history, format_report

EXIT_OK = 0
EXIT_WARNING = 1
EXIT_CRITICAL = 2
EXIT_ERROR = 3


def build_parser():
    """Create the argument parser (separate function so tests can use it)."""
    parser = argparse.ArgumentParser(
        prog="hmh",
        description="Home media hub: Arlo camera health checks.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--config", metavar="PATH",
        help="Config file (default: ~/.home-media-hub/config.toml).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="Check device health now.")
    check.add_argument(
        "--no-record", action="store_true",
        help="Do not save this reading to history.",
    )

    history = sub.add_parser("history", help="Show stored readings.")
    history.add_argument("--device", metavar="NAME", help="Only this device.")
    history.add_argument(
        "--days", type=int, default=7, metavar="N",
        help="How many days back to show (default: 7).",
    )

    sub.add_parser("dump-status", help="Print raw device status fields as JSON.")
    sub.add_parser(
        "check-credentials",
        help="Check the email and password for hidden characters (does not contact Arlo).",
    )
    return parser


def _exit_code_for(issues):
    """Map the worst issue severity to the documented exit code."""
    worst = worst_severity(issues)
    if worst is None:
        return EXIT_OK
    return EXIT_CRITICAL if worst is Severity.CRITICAL else EXIT_WARNING


def _cmd_check(args, config, source_factory, out):
    with source_factory(config) as source:
        statuses = source.fetch()
    if not args.no_record:
        with HistoryStore(config.history_path) as store:
            store.record(statuses)
    issues = evaluate(statuses, config.thresholds)
    print(format_report(statuses, issues), file=out)
    return _exit_code_for(issues)


def _cmd_history(args, config, out):
    if args.days < 1:
        raise ConfigError("--days must be 1 or more.")
    with HistoryStore(config.history_path) as store:
        readings = store.readings(device_name=args.device, days=args.days)
    print(format_history(readings), file=out)
    return EXIT_OK


def _cmd_dump_status(config, source_factory, out):
    with source_factory(config) as source:
        raw = source.raw_attributes()
    # default=str turns anything JSON can't handle (e.g. datetimes) into text.
    print(json.dumps(raw, indent=2, sort_keys=True, default=str), file=out)
    return EXIT_OK


def _cmd_check_credentials(config, out):
    """Report on the credentials without contacting Arlo.

    The password itself is never printed: only whether it is set and how
    many characters it has, so you can compare with what you expect.
    """
    arlo = config.arlo
    print(f"Username: {arlo.username}", file=out)
    if not arlo.password:
        print(f"Password: NOT SET (set the {ARLO_PASSWORD_ENV} environment variable)", file=out)
        return EXIT_ERROR
    print(f"Password: set ({len(arlo.password)} characters)", file=out)
    # Always check the password here, even if skip_password_check is set:
    # this command exists precisely to show what the check finds.
    problems = credential_problems(arlo.username, arlo.password)
    if not problems:
        print("No hidden or unusual characters found.", file=out)
        return EXIT_OK
    for problem in problems:
        print(f"PROBLEM: {problem}", file=out)
    return EXIT_ERROR


def main(argv=None, source_factory=ArloStatusSource, out=None, err=None):
    """Run the CLI and return an exit code.

    The keyword arguments exist so tests can supply a fake Arlo source and
    capture output instead of printing to the real terminal.
    """
    out = out or sys.stdout
    err = err or sys.stderr
    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.config)
        if args.command == "check":
            return _cmd_check(args, config, source_factory, out)
        if args.command == "history":
            return _cmd_history(args, config, out)
        if args.command == "check-credentials":
            return _cmd_check_credentials(config, out)
        return _cmd_dump_status(config, source_factory, out)
    except (ConfigError, ArloError) as exc:
        # Expected problems get a short, friendly message rather than a traceback.
        print(f"Error: {exc}", file=err)
        return EXIT_ERROR
