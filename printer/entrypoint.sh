#!/bin/sh
set -eu

queue_uri=${OPATEK_M100_URI:-smb://sunnyvale/M100}
ppd=${OPATEK_M100_PPD:-/printer/M100.ppd}
case "$queue_uri" in
  smb://*) ;;
  *) echo 'OPATEK_M100_URI must use smb://.' >&2; exit 2 ;;
esac
case "$queue_uri" in
  *[[:space:]]*) echo 'OPATEK_M100_URI contains unsupported whitespace.' >&2; exit 2 ;;
esac

export CUPS_SERVER=localhost:631
cupds_pid=''
stop_cups() {
  if [ -n "$cupds_pid" ]; then
    kill -TERM "$cupds_pid" 2>/dev/null || true
    wait "$cupds_pid" 2>/dev/null || true
  fi
}
trap stop_cups TERM INT
cupsd -f &
cupds_pid=$!
ready=0
for attempt in $(seq 1 30); do
  if lpstat -r >/dev/null 2>&1; then ready=1; break; fi
  sleep 1
done
if [ "$ready" -ne 1 ]; then echo 'CUPS did not become ready.' >&2; exit 1; fi

if [ -n "${OPATEK_M100_NATIVE:-}" ]; then
  if [ ! -f /run/secrets/m100_auth ] || [ ! -r /run/secrets/m100_auth ]; then
    echo 'The M100 SMB authentication file is missing or unreadable.' >&2
    exit 1
  fi
  native_uri=m100smb://${queue_uri#smb://}
  if ! lpadmin -p M100 -E -v "$native_uri" -m raw -o printer-error-policy=abort-job; then
    echo 'Could not configure the native M100 CUPS queue.' >&2
    exit 1
  fi
elif [ -r "$ppd" ]; then
  if ! lpadmin -p M100 -E -v "$queue_uri" -P "$ppd" >/dev/null 2>&1; then
    echo 'Could not configure the M100 CUPS queue. Check its SMB URI and Linux PPD.' >&2
    exit 1
  fi
else
  if ! lpadmin -p M100 -E -v "$queue_uri" -m raw >/dev/null 2>&1; then
    echo 'Could not configure the provisional raw M100 queue. Check its SMB URI.' >&2
    exit 1
  fi
fi
lpoptions -p M100 -o printer-is-shared=false >/dev/null 2>&1 || true
wait "$cupds_pid"
