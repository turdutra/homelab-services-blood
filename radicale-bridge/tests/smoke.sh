#!/usr/bin/env bash
# End-to-end smoke test against a running bridge. Creates, edits and deletes its own items only.
# Usage: BRIDGE=http://127.0.0.1:8080 TOKEN=... [EVENT_CAL=id] [TODO_CAL=id] tests/smoke.sh
set -euo pipefail
B=${BRIDGE:?set BRIDGE}; H="Authorization: Bearer ${TOKEN:?set TOKEN}"; J="Content-Type: application/json"
fail() { echo "FAIL: $*"; exit 1; }
req() { curl -sS -H "$H" -H "$J" -w '\n%{http_code}' "$@"; }
check() { # check <expected-code> <curl args...>; prints body
  local exp=$1; shift; local out; out=$(req "$@"); local code=${out##*$'\n'}; local body=${out%$'\n'*}
  [[ $code == "$exp" ]] || fail "$* -> $code (expected $exp): $body"; printf '%s' "$body"; }
field() { python3 -c "import json,sys;print(json.load(sys.stdin)$1)"; }

[[ $(curl -s -o /dev/null -w '%{http_code}' "$B/calendars") == 401 ]] || fail "no-token request was not rejected"
check 200 "$B/calendars" >/dev/null && echo "ok calendars"
check 200 "$B/events?days=7" >/dev/null && echo "ok list events"
check 200 "$B/todos" >/dev/null && echo "ok list todos"

E=$(check 200 -X POST "$B/events" -d "{\"title\":\"bridge smoke test\",\"start\":\"2030-01-01 10:00\"${EVENT_CAL:+,\"calendar\":\"$EVENT_CAL\"}}")
EU=$(field "['uid']" <<<"$E"); EC=$(field "['calendar']" <<<"$E")
[[ $(field "['end']" <<<"$E") == 2030-01-01T11:00:00* ]] || fail "default 1h duration: $E"
check 200 -X PATCH "$B/events/$EC/$EU" -d '{"start":"2030-01-02 09:00","location":"here"}' | grep -q '2030-01-02T10:00' || fail "move keeps duration"
check 422 -X PATCH "$B/events/$EC/$EU" -d '{"end":"2029-01-01 00:00"}' >/dev/null
# Form-style edits: every field sent, empty strings mean "unchanged" for title/start/end.
check 200 -X PATCH "$B/events/$EC/$EU" -d '{"title":"","start":"","end":"","allDay":false,"location":"","description":"d"}' \
  | grep -q '"title":"bridge smoke test"' || fail "empty title kept"
A=$(check 200 -X PATCH "$B/events/$EC/$EU" -d '{"title":"","start":"2030-01-02 09:00:00","end":"2030-01-03 09:00:00","allDay":true,"location":"","description":""}')
[[ $(field "['timeLabel']" <<<"$A") == "All day · until "* ]] || fail "all-day span: $A"
check 200 -X PATCH "$B/events/$EC/$EU" -d '{"title":"","start":"2030-01-02","end":"2030-01-03","allDay":false,"location":"","description":""}' \
  | grep -q '"startForm":"2030-01-02 09:00:00","endForm":"2030-01-02 10:00:00"' || fail "all-day -> timed"
check 200 "$B/event?key=$EC/$EU" | grep -q '"title":"bridge smoke test"' || fail "get event by key"
check 422 "$B/event?key=nokey" >/dev/null
check 200 -X DELETE "$B/events/$EC/$EU" >/dev/null
check 404 -X DELETE "$B/events/$EC/$EU" >/dev/null && echo "ok event create/edit/delete"

T=$(check 200 -X POST "$B/todos" -d "{\"title\":\"bridge smoke test\",\"due\":\"2030-01-01\"${TODO_CAL:+,\"calendar\":\"$TODO_CAL\"}}")
TU=$(field "['uid']" <<<"$T"); TC=$(field "['calendar']" <<<"$T")
[[ $(check 200 -X PATCH "$B/todos/$TC/$TU" -d '{"completed":true}' | field "['completed']") == True ]] || fail "complete"
check 200 "$B/todos" | grep -q "$TU" && fail "completed todo listed as open"
check 200 "$B/todos?includeCompleted=true" | grep -q "$TU" || fail "completed todo missing"
check 200 -X PATCH "$B/todos/$TC/$TU" -d '{"completed":false,"title":"bridge smoke test (reopened)"}' >/dev/null
check 200 "$B/todo?key=$TC/$TU" | grep -q 'reopened' || fail "get todo by key"
check 200 -X DELETE "$B/todos/$TC/$TU" >/dev/null && echo "ok todo create/complete/reopen/delete"
echo "ALL OK"
