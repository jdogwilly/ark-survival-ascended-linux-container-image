#!/bin/bash
# Runs start_server outside the container, with stand-ins for SteamCMD, Proton and asa-ctrl.
# Usage: tests/start_server.test.sh
# shellcheck disable=SC2016 # the stand-ins expand their variables later, on purpose
set -uo pipefail

script="$(cd "$(dirname "$0")/.." && pwd)/root/usr/bin/start_server"
failed=0
T=""
trap 'rm -rf "$T"' EXIT

stub() { printf '#!/bin/bash\n%s\n' "$2" >"$1"; chmod +x "$1"; }

# A fresh container with an installed game. The stand-ins log to $T/calls.
setup() {
  rm -rf "$T"
  # An empty $T would make every path below point at the root directory
  T="$(TMPDIR='' mktemp -d)" && [ -d "$T" ] || exit 1
  export T ASA_HOME="$T/home" ASA_CTRL="$T/bin/asa-ctrl" TMPDIR="$T/tmp"
  export SERVER_PASSWORD='join+me.now' ADMIN_PASSWORD='adm/in&pass'
  export ASA_START_PARAMS='Map?listen?ServerPassword=${SERVER_PASSWORD}?ServerAdminPassword=${ADMIN_PASSWORD} -x'
  export STEAMCMD_RETRY_DELAY=0 STEAMCMD_MAX_RETRIES=2 STEAMCMD_TIMEOUT=60 MIN_UPTIME_SECONDS=900 STOP_KILL_SECONDS=1
  unset ASA_UPDATE_KEY STOP_WARN_SECONDS
  files="$ASA_HOME/server-files"
  proton="$ASA_HOME/Steam/compatibilitytools.d/GE-Proton10-17"
  mkdir -p "$T/bin" "$T/tmp" "$ASA_HOME/steamcmd/linux32" "$files/steamapps" "$files/ShooterGame/Binaries/Win64" \
    "$proton/files/share/default_pfx"
  touch "$proton/files/share/default_pfx/system.reg"
  echo '"StateFlags"		"4"' >"$files/steamapps/appmanifest_2430930.acf"
  # Do not depend on the free space of the machine that runs the tests
  stub "$T/bin/df" 'echo header; echo "disk 0 0 ${FREE_KB:-99999999}"'
  stub "$T/bin/pkill" 'echo "pkill $*" >>"$T/calls"; touch "$T/quit"'
  stub "$T/bin/cli-asa-mods" ''
  command -v envsubst >/dev/null || stub "$T/bin/envsubst" \
    'python3 -c "import os,sys; print(os.path.expandvars(sys.stdin.read()), end=str())"'
  stub "$T/bin/asa-ctrl" 'echo "asa-ctrl $*" >>"$T/calls"; touch "$T/quit"'
  stub "$ASA_HOME/steamcmd/steamcmd.sh" 'echo steamcmd >>"$T/calls"'
  # The game prints its command line and runs until told to quit
  stub "$proton/proton" 'echo "game $*"; echo "admin is $ADMIN_PASSWORD"; echo game >>"$T/calls"
    while [ ! -e "$T/quit" ]; do sleep 0.05; done'
}

start() { rm -f "$T/quit" "$T/calls"; PATH="$T/bin:$PATH" bash "$script" >"$T/out" 2>&1 & pid=$!; }
until_called() { for _ in {1..200}; do grep -qs "$1" "$T/calls" && return; sleep 0.05; done; echo "never called: $1"; }
finish() { wait "$pid"; code=$?; calls="$(tr '\n' '|' <"$T/calls")"; }
check() { # name, actual, expected
  if [ "$2" = "$3" ]; then echo "ok   $1"; else
    echo "FAIL $1: got '$2', want '$3'"; tail -5 "$T/out"; failed=1; fi
}

setup; start; until_called '^game'; kill -TERM "$pid"; finish
check "stop: saves through asa-ctrl and exits cleanly" "$code $calls" "0 steamcmd|game|asa-ctrl stop --warn 0|"
check "passwords: not in the output" "$(grep -cE 'join|adm/in' "$T/out")" 0
check "passwords: masked where they were" "$(grep -c 'ServerPassword=\*\*\*\*?ServerAdminPassword=\*\*\*\* -x' "$T/out")" 2
check "passwords: masked outside the parameters" "$(grep -c '^admin is \*\*\*\*$' "$T/out")" 1

setup; export STOP_WARN_SECONDS=60; start; until_called '^game'; kill -TERM "$pid"; sleep 0.3; kill -TERM "$pid" 2>/dev/null; finish
check "stop: passes the warning time, a second signal changes nothing" "$calls" "steamcmd|game|asa-ctrl stop --warn 60|"

setup; stub "$T/bin/asa-ctrl" 'echo "asa-ctrl $*" >>"$T/calls"; exit 8'; export ASA_UPDATE_KEY=a
start; until_called '^game'; kill -TERM "$pid"; finish
check "stop: kills a frozen game" "$calls" "steamcmd|game|asa-ctrl stop --warn 0|pkill -KILL -f ArkAscendedServer|AsaApiLoader|"
start; until_called '^game'; touch "$T/quit"; finish
check "update key: files are checked after a freeze" "$calls" "steamcmd|game|"

setup; stub "$T/bin/asa-ctrl" 'echo "asa-ctrl $*" >>"$T/calls"; (sleep 1; touch "$T/quit") & exit 8'
export STOP_KILL_SECONDS=20; start; until_called '^game'; kill -TERM "$pid"; finish
check "stop: does not kill a game that is already shutting down" "$code $calls" "0 steamcmd|game|asa-ctrl stop --warn 0|"

setup; stub "$ASA_HOME/steamcmd/steamcmd.sh" 'echo steamcmd >>"$T/calls"; exec sleep 30'
start; until_called '^steamcmd'; begin=$SECONDS; kill -TERM "$pid"; finish
check "stop: does not wait for a running download" "$code $((SECONDS - begin < 10))" "143 1"

setup; export ASA_UPDATE_KEY=a MIN_UPTIME_SECONDS=0; start; until_called '^game'; touch "$T/quit"; finish
check "update key: updates the first time" "$calls" "steamcmd|game|"
start; until_called '^game'; touch "$T/quit"; finish
check "update key: same key skips SteamCMD" "$calls" "game|"
FREE_KB=1 start; until_called '^game'; touch "$T/quit"; finish
check "update key: no disk space needed without an update" "$calls" "game|"
export ASA_UPDATE_KEY=b; start; until_called '^game'; touch "$T/quit"; finish
check "update key: a new key updates" "$calls" "steamcmd|game|"
echo '"StateFlags" "1026"' >"$files/steamapps/appmanifest_2430930.acf"; start; until_called '^game'; touch "$T/quit"; finish
check "update key: an incomplete installation is always updated" "$calls" "steamcmd|game|"

setup; export ASA_UPDATE_KEY=a; stub "$proton/proton" 'echo game >>"$T/calls"; exit 3'; start; finish
check "crash: keeps the exit code" "$code" 3
start; finish
check "crash: files are checked after an early crash" "$calls" "steamcmd|game|"

setup; stub "$ASA_HOME/steamcmd/steamcmd.sh" 'echo steamcmd >>"$T/calls"; exit 1'; start; until_called '^game'; touch "$T/quit"; finish
check "Steam outage: starts the installed version" "$calls" "steamcmd|steamcmd|game|"
rm "$files/steamapps/appmanifest_2430930.acf"; start; finish
check "Steam outage: fails without an installation" "$code $calls" "203 steamcmd|steamcmd|"

setup; stub "$ASA_HOME/steamcmd/steamcmd.sh" 'echo steamcmd >>"$T/calls"; exec sleep 30'; export STEAMCMD_TIMEOUT=1
start; until_called '^game'; touch "$T/quit"; finish
check "SteamCMD hangs: gives up and starts the installed version" "$calls" "steamcmd|steamcmd|game|"

# The game log is a file. The game renames the old one and crashes right after writing the new one.
for old in renamed emptied missing; do
  setup; log="$files/ShooterGame/Saved/Logs/ShooterGame.log"
  [ "$old" = missing ] || { mkdir -p "${log%/*}"; seq -f 'previous run %g' 500 >"$log"; }
  [ "$old" = renamed ] && rename="mv '$log' '$log.old';" || rename=""
  stub "$proton/proton" "echo game >>\"\$T/calls\"; sleep 0.5; $rename
    printf 'Commandline: Map?ServerPassword=%s?x\r\nFatal error!\r\n' \"\$SERVER_PASSWORD\" >'$log'; exit 3"
  start; finish
  check "game log: shown until the end, masked ($old)" \
    "$code $(grep -A1 '^Commandline' "$T/out" | tr '\n' '|')" "3 Commandline: Map?ServerPassword=****?x|Fatal error!|"
  check "game log: without the previous run ($old)" "$(grep -c 'previous run' "$T/out")" 0
  check "game log: tail does not stay behind ($old)" "$(pgrep -fc "tail .*$T" || true)" 0
done

# A damaged download state: SteamCMD works again only once it is gone
damaged() { # what SteamCMD does while the state is damaged
  setup; mkdir -p "$files/steamapps/downloading" "$files/steamapps/compatdata/keep"
  echo '"StateFlags" "1026"' >"$files/steamapps/appmanifest_2430930.acf"
  stub "$ASA_HOME/steamcmd/steamcmd.sh" "echo steamcmd >>\"\$T/calls\"
    [ -e '$files/steamapps/downloading' ] || { echo '\"StateFlags\" \"4\"' >'$files/steamapps/appmanifest_2430930.acf'; exit 0; }
    $1"
}
damaged 'exec sleep 30'
for _ in 1 2; do start; until_called '^steamcmd'; kill -TERM "$pid"; finish; done
start; until_called '^game'; touch "$T/quit"; finish
check "stuck update: repaired after two restarts" "$calls" "steamcmd|game|"
check "stuck update: keeps the Wine prefixes" "$(cd "$files/steamapps/compatdata" && echo ./*)" "./2430930 ./keep"
check "stuck update: the count starts over" "$([ -e "$files/.update-attempts" ] || echo gone)" gone

damaged 'echo "Error! App 2430930 state is 0x402 after update job."; exit 8'; export STEAMCMD_MAX_RETRIES=3
start; until_called '^game'; touch "$T/quit"; finish
check "failing update: repaired on the third attempt" "$calls" "steamcmd|steamcmd|steamcmd|game|"

# An old installation: Steam knows an update, but denies access to the manifest of the installed build
outdated() { # what SteamCMD does without the old manifest
  setup; export STEAMCMD_MAX_RETRIES=4
  stub "$ASA_HOME/steamcmd/steamcmd.sh" "echo steamcmd >>\"\$T/calls\"; m='$files/steamapps/appmanifest_2430930.acf'
    if [ -e \"\$m\" ] && ! grep -q 1026 \"\$m\"; then echo '\"StateFlags\" \"6\"' >\"\$m\"
      echo \"Error! App '2430930' state is 0x6 after update job.\"; exit 8; fi
    $1"
  start; until_called '^game'; touch "$T/quit"; finish
}
outdated "echo '\"StateFlags\" \"4\"' >\"\$m\""
check "outdated installation: updated on the third attempt" "$calls" "steamcmd|steamcmd|steamcmd|game|"
fails="echo '\"StateFlags\" \"1026\"' >\"\$m\"; echo 'state is 0x402 after update job'; exit 8"
outdated "$fails"
check "outdated installation: started if the repair fails too" "$calls" "steamcmd|steamcmd|steamcmd|steamcmd|game|"
outdated "echo ' Update state (0x81) verifying update, progress: 5.00'; $fails" >/dev/null
check "outdated installation: not started once files were replaced" "$code $calls" "203 steamcmd|steamcmd|steamcmd|steamcmd|"

damaged 'echo "FAILED (No Connection)"; exit 5'; export STEAMCMD_MAX_RETRIES=4; start; finish
check "Steam outage: keeps a partial download" "$code $(cd "$files/steamapps" && echo ./*)" \
  "203 ./appmanifest_2430930.acf ./compatdata ./downloading"

setup; stub "$ASA_HOME/steamcmd/steamcmd.sh" 'echo steamcmd >>"$T/calls"; exec sleep 30'; export STEAMCMD_TIMEOUT=1 STEAMCMD_MAX_RETRIES=4
start; until_called '^game'; touch "$T/quit"; finish
check "stuck update: an intact installation is not touched" "$(cat "$files/steamapps/appmanifest_2430930.acf")" '"StateFlags"		"4"'

setup; FREE_KB=1 start; until_called '^game'; touch "$T/quit"; finish
check "disk: low space does not stop an installed game" "$calls" "steamcmd|game|"
rm "$files/steamapps/appmanifest_2430930.acf"; rm "$T/calls"; FREE_KB=1 start; wait "$pid"
check "disk: low space stops a first installation" "$?" 202

setup; mkdir -p "$files/steamapps/compatdata/2430930.partial/half"; start; until_called '^game'; touch "$T/quit"; finish
check "Wine prefix: a half-copied one is replaced" "$(cd "$files/steamapps/compatdata" && echo ./* ./*/*)" \
  "./2430930 ./2430930/system.reg"

exit "$failed"
