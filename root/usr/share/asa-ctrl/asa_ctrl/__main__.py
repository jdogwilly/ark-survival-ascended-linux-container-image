#!/usr/bin/env python3
"""Main CLI entry point for ASA Control."""

import argparse
import sys

from . import rcon, mods, server, exit_codes
from .errors import (
    RconAuthenticationError,
    RconPasswordNotFoundError,
    RconPortNotFoundError,
    RconNotEnabledError,
    ModAlreadyEnabledError
)


def exit_with_error(message: str, code: int) -> None:
    """
    Print an error message and exit with a specific code.

    Args:
        message: The error message
        code: The exit code
    """
    print(f"Error: {message}", file=sys.stderr)
    sys.exit(code)


def handle_rcon_command(args: argparse.Namespace) -> None:
    """
    Handle the 'rcon' subcommand.

    Args:
        args: Parsed command-line arguments
    """
    if not args.exec:
        print("Error: --exec is required for rcon command", file=sys.stderr)
        sys.exit(1)

    try:
        password = rcon.identify_password()
        port = rcon.identify_port()

        response = rcon.exec_command('127.0.0.1', port, args.exec, password, timeout=args.timeout)

        if response.type == rcon.PacketType.RESPONSE_VALUE:
            print(response.body)
        else:
            exit_with_error(
                f"RCON command execution failed: {response}",
                exit_codes.RCON_COMMAND_EXECUTION_FAILED
            )

    except RconPasswordNotFoundError:
        exit_with_error(
            "Could not read RCON password. Make sure it is properly configured, "
            "either as start parameter ?ServerAdminPassword=mypass or in "
            "GameUserSettings.ini in the [ServerSettings] section as "
            "ServerAdminPassword=mypass",
            exit_codes.RCON_PASSWORD_NOT_FOUND
        )
    except RconPortNotFoundError:
        exit_with_error(
            "Could not read RCON port. Make sure it is properly configured, "
            "either as start parameter ?RCONPort=27020 or in GameUserSettings.ini "
            "in the [ServerSettings] section as RCONPort=27020",
            exit_codes.RCON_PASSWORD_NOT_FOUND
        )
    except RconNotEnabledError:
        exit_with_error(
            "RCON is not enabled on the server. Enable it by setting RCON_ENABLED=true "
            "environment variable, or by adding ?RCONEnabled=True to ASA_START_PARAMS, "
            "or by adding RCONEnabled=True to GameUserSettings.ini [ServerSettings] section.",
            exit_codes.RCON_NOT_ENABLED
        )
    except RconAuthenticationError:
        exit_with_error(
            "Could not execute this RCON command. Authentication failed (wrong server password).",
            exit_codes.RCON_PASSWORD_WRONG
        )
    except Exception as e:
        exit_with_error(
            f"Unexpected error: {e}",
            exit_codes.RCON_COMMAND_EXECUTION_FAILED
        )


def handle_mods_command(args: argparse.Namespace) -> None:
    """
    Handle the 'mods' subcommand.

    Args:
        args: Parsed command-line arguments
    """
    if args.enable:
        try:
            db = mods.ModDatabase.get_instance()
            db.enable_mod(args.enable)
            print(f"Enabled mod id '{args.enable}' successfully. The server will download the mod upon startup.")
        except ModAlreadyEnabledError:
            exit_with_error(
                "This mod is already enabled! Use 'asa-ctrl mods --list' to see what mods are currently enabled.",
                exit_codes.MOD_ALREADY_ENABLED
            )
        except Exception as e:
            exit_with_error(f"Failed to enable mod: {e}", 1)

    elif args.list:
        db = mods.ModDatabase.get_instance()
        all_mods = db.get_all_mods()

        if not all_mods:
            print("No mods configured.")
            return

        print("Configured mods:")
        for mod in all_mods:
            status = "enabled" if mod.get('enabled', False) else "disabled"
            print(f"  - {mod['mod_id']} ({mod.get('name', 'unknown')}) [{status}]")

    else:
        print("Error: Please specify --enable <mod_id> or --list", file=sys.stderr)
        sys.exit(1)


def handle_server_command(args: argparse.Namespace) -> None:
    """Handle 'alive', 'players' and 'stop'. Meant for probes and shutdown hooks."""
    try:
        if args.command == 'alive':
            if not server.is_running():
                exit_with_error("the game process is not running", exit_codes.SERVER_NOT_RUNNING)
            if not server.answers(args.timeout):
                exit_with_error("the game is running but does not answer RCON", exit_codes.SERVER_UNRESPONSIVE)
        elif args.command == 'players':
            count = server.players(args.timeout)
            print(count)
            if count == 'unresponsive':
                sys.exit(exit_codes.SERVER_UNRESPONSIVE)
        elif not server.stop(args.warn):
            exit_with_error("the server did not take the commands, nothing was saved", exit_codes.SERVER_UNRESPONSIVE)
    except (RconPasswordNotFoundError, RconNotEnabledError) as e:
        exit_with_error(f"RCON is not usable: {e}", exit_codes.RCON_NOT_ENABLED)


def main() -> None:
    """Main entry point for the CLI."""
    parser = argparse.ArgumentParser(
        prog='asa-ctrl',
        description='Command-line interface for ARK: Survival Ascended server management'
    )

    subparsers = parser.add_subparsers(dest='command', help='Available commands')

    # RCON subcommand
    rcon_parser = subparsers.add_parser(
        'rcon',
        help='Execute RCON commands on the server'
    )
    rcon_parser.add_argument(
        '--exec',
        type=str,
        help='RCON command to execute (e.g., "saveworld")'
    )

    rcon_parser.add_argument(
        '--timeout',
        type=float,
        default=rcon.DEFAULT_TIMEOUT,
        metavar='SECONDS',
        help='How long to wait for an answer (default: %(default)s)'
    )

    # Probe and shutdown subcommands
    for name, help_text in (
        ('alive', 'Fail when the game process is gone or no longer answers RCON'),
        ('players', 'Print the number of players online, "unknown" or "unresponsive"'),
    ):
        probe_parser = subparsers.add_parser(name, help=help_text)
        probe_parser.add_argument(
            '--timeout',
            type=float,
            default=server.PROBE_TIMEOUT,
            metavar='SECONDS',
            help='How long the server may take to answer (default: %(default)s)'
        )
    stop_parser = subparsers.add_parser('stop', help='Warn players, save the world and exit the game')
    stop_parser.add_argument(
        '--warn',
        type=float,
        default=0,
        metavar='SECONDS',
        help='Warn in chat and wait this long, if anyone is online (default: %(default)s)'
    )

    # Mods subcommand
    mods_parser = subparsers.add_parser(
        'mods',
        help='Manage server mods'
    )
    mods_parser.add_argument(
        '--enable',
        type=int,
        metavar='MOD_ID',
        help='Enable a mod by its ID'
    )
    mods_parser.add_argument(
        '--list',
        action='store_true',
        help='List all configured mods'
    )

    # Parse arguments
    args = parser.parse_args()

    # Handle commands
    if args.command == 'rcon':
        handle_rcon_command(args)
    elif args.command == 'mods':
        handle_mods_command(args)
    elif args.command in ('alive', 'players', 'stop'):
        handle_server_command(args)
    else:
        parser.print_help()
        sys.exit(0)


if __name__ == '__main__':
    main()
