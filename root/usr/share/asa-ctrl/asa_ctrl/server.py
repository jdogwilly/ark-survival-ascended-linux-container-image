"""Questions and actions about the running game server: is it alive, who is on it, stop it."""

import re
import time
from pathlib import Path

from . import rcon
from .errors import RconAuthenticationError

GAME_PROCESSES = ('ArkAscendedServer', 'AsaApiLoader')

# How long an answer may take before the server counts as frozen.
PROBE_TIMEOUT = 20.0


def is_running(proc: Path = Path('/proc')) -> bool:
    """Whether a game process exists. A frozen server still has one."""
    for cmdline in proc.glob('[0-9]*/cmdline'):
        try:
            text = cmdline.read_bytes().decode('utf-8', errors='replace')
        except OSError:
            continue  # the process ended meanwhile
        if any(name in text for name in GAME_PROCESSES):
            return True
    return False


def execute(command: str, timeout: float = PROBE_TIMEOUT) -> str:
    """Run an RCON command on the local server and return its answer."""
    return rcon.exec_command(
        '127.0.0.1', rcon.identify_port(), command, rcon.identify_password(), timeout=timeout
    ).body


def answers(timeout: float = PROBE_TIMEOUT) -> bool:
    """
    Whether the server answers RCON at all.

    A refused password is an answer too: the server works, only the password is off.
    Restarting it for that would kick everyone and change nothing.
    """
    try:
        execute('ListPlayers', timeout)
    except RconAuthenticationError:
        return True
    except (OSError, ValueError):
        return False
    return True


def count_players(answer: str):
    """Number of players in a ListPlayers answer, or None when it is not recognisable."""
    # One "0. Name, id" line per player. Names can contain commas.
    count = len(re.findall(r'^\s*\d+\. ', answer, re.MULTILINE))
    if count:
        return count
    return 0 if 'no players connected' in answer.lower() else None


def players(timeout: float = PROBE_TIMEOUT) -> str:
    """Player count as text, "unknown" (it answers, but not usefully) or "unresponsive"."""
    try:
        count = count_players(execute('ListPlayers', timeout))
    except RconAuthenticationError:
        return 'unknown'
    except (OSError, ValueError):
        return 'unresponsive'
    return 'unknown' if count is None else str(count)


def stop(warn_seconds: float = 0, sleep=time.sleep) -> bool:
    """
    Warn the players, save the world and tell the game to exit.

    Returns False when the server does not take the commands, so nothing was saved.
    The caller waits for the process to end.
    """
    online = players()
    if online == 'unresponsive':
        return False
    try:
        if online != '0' and warn_seconds > 0:
            execute(f'ServerChat Server restarting in {warn_seconds:.0f} seconds')
            sleep(warn_seconds)
        execute('SaveWorld', rcon.DEFAULT_TIMEOUT)
    except (RconAuthenticationError, OSError, ValueError):
        return False
    try:
        execute('DoExit')
    except (OSError, ValueError):
        pass  # the game may close the connection instead of answering
    return True
