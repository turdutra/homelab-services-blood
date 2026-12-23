# radicale-bridge

A small JSON API over a CalDAV server (built for Radicale) so a Homarr custom widget can show
and edit calendar events and to-dos.

```
Homarr custom widget ──JSON──▶ radicale-bridge ──CalDAV──▶ Radicale
```

## API

All endpoints except `/health` need `Authorization: Bearer $BRIDGE_TOKEN`.
Times are ISO 8601; input without an offset is read in `TZ`. All-day `end` is the inclusive last day.

| Method | Path | Notes |
|---|---|---|
| GET | `/health` | liveness |
| GET | `/calendars` | `{calendars:[{id,name,events,todos}]}` |
| GET | `/events?days=14&past=0&calendar=&birthdays=true` | recurring events are expanded into occurrences; without `calendar`, contact birthdays (`BDAY` in the CardDAV address books) are added as read-only all-day entries with `birthday:true` and calendar `birthdays` |
| POST | `/events` | `{title,start,end?,allDay?,location?,description?,calendar?}` |
| PATCH | `/events/{calendar}/{uid}` | any subset of the fields; moving `start` keeps the duration; recurring = whole series |
| DELETE | `/events/{calendar}/{uid}` | recurring = whole series |
| GET | `/todos?includeCompleted=false&calendar=` | open first, then by due date and priority |
| POST | `/todos` | `{title,due?,priority?(1 high-9 low),description?,calendar?}` |
| PATCH | `/todos/{calendar}/{uid}` | e.g. `{completed:true}` |
| DELETE | `/todos/{calendar}/{uid}` | |

Errors are `{"detail": "..."}`. Without `calendar`, new items go to the first collection that supports them.

## Configuration

| Variable | |
|---|---|
| `CALDAV_URL` | Radicale base URL as seen from the container, e.g. `http://192.168.1.10:5232/` |
| `CALDAV_USERNAME`, `CALDAV_PASSWORD` | Radicale account |
| `BRIDGE_TOKEN` | random secret, e.g. `openssl rand -hex 32`; stored in Homarr as the widget's bearer credential |
| `TZ` | IANA timezone, e.g. `America/Toronto` |
| `PORT` | default `8080` |
| `CALENDARS` | optional comma-separated collection ids to expose |
| `ADDRESSBOOKS` | optional comma-separated address book ids whose birthdays are listed (default: all) |

## Tests

`pytest tests` starts a throwaway Radicale. It also compares the occurrences of random recurring events
with the Python library `recurring-ical-events`. `tests/smoke.sh` checks a running bridge
(`BRIDGE=http://127.0.0.1:8080 TOKEN=... tests/smoke.sh`) and only touches items it creates.
