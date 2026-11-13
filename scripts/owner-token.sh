#!/bin/bash
# Puts the dashboard's owner token on the clipboard, and optionally into the
# login keychain, without ever printing it.
#
# The token unlocks editing on espresso.leozh.net: paste it into the unlock
# field and the browser keeps it in localStorage for that site.
#
# It is never echoed on purpose. Anything printed to a terminal ends up in
# scrollback, in a shell transcript, and in any session log - which for a live
# credential is a worse place than the secret store it came from.
set -euo pipefail

SECRET_ID="${SECRET_ID:-la-marzocco-dashboard-log-token}"
export AWS_PROFILE="${AWS_PROFILE:-leo}"
export AWS_REGION="${AWS_REGION:-us-west-2}"
export AWS_PAGER=""

usage() {
    cat <<USAGE
usage: $(basename "$0") [--copy] [--keychain] [--print]

  --copy      (default) place the token on the clipboard
  --keychain  also store it in the login keychain, so Keychain Access and
              Passwords.app can offer it for espresso.leozh.net
  --print     write it to stdout. Avoid unless you are piping it somewhere:
              see the note above about terminal scrollback.
USAGE
}

MODE_COPY=1; MODE_KEYCHAIN=0; MODE_PRINT=0
while [ $# -gt 0 ]; do
    case "$1" in
        --copy) MODE_COPY=1 ;;
        --keychain) MODE_KEYCHAIN=1 ;;
        --print) MODE_PRINT=1; MODE_COPY=0 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

# Read once, keep it in a variable, and never pass it as a command argument -
# arguments are visible to anyone who can run ps while the command is running.
TOKEN="$(aws secretsmanager get-secret-value --secret-id "$SECRET_ID" \
            --query SecretString --output text \
         | python3 -c 'import sys, json; sys.stdout.write(json.load(sys.stdin)["token"])')"

if [ -z "$TOKEN" ]; then
    echo "could not read a token from $SECRET_ID" >&2
    exit 1
fi

if [ "$MODE_PRINT" = 1 ]; then
    printf '%s' "$TOKEN"
    exit 0
fi

if [ "$MODE_COPY" = 1 ]; then
    printf '%s' "$TOKEN" | pbcopy
    echo "owner token copied to the clipboard (${#TOKEN} characters, not shown)"
fi

if [ "$MODE_KEYCHAIN" = 1 ]; then
    # -U updates in place if it already exists, so re-running after a rotation
    # replaces the stored value rather than adding a second entry.
    #
    # -w is given with NO value, which makes security read the password from
    # stdin instead of from the command line. This matters: an earlier version
    # passed it as `-w "$TOKEN"`, and macOS process arguments are world-readable,
    # so any local user running `ps auxww` during the fraction of a second the
    # command ran could have read the token - as could any process-accounting or
    # EDR agent that records argv. The value is fed twice because security
    # prompts for the password and then to confirm it.
    if printf '%s\n%s\n' "$TOKEN" "$TOKEN" \
         | security add-internet-password \
               -a "owner" \
               -s "espresso.leozh.net" \
               -r "htps" \
               -l "espresso.leozh.net (dashboard owner token)" \
               -j "Unlocks editing on the espresso dashboard. Managed by scripts/owner-token.sh." \
               -T "" -U -w >/dev/null 2>&1
    then
        echo "stored in the login keychain for espresso.leozh.net"
    else
        echo "could not write to the keychain" >&2
        exit 1
    fi
fi
