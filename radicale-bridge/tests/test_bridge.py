"""End-to-end tests against a real Radicale.

Occurrences of random recurring events are compared with the recurring-ical-events library.
"""

import datetime as dt
import json
import os
import random
import socket
import subprocess
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import icalendar
import pytest
import recurring_ical_events
from dateutil.rrule import rrulestr

HERE = Path(__file__).resolve().parent
BINARY = os.environ.get("BINARY", str(HERE.parents[1] / "build/radicale-bridge"))
HOME = ZoneInfo("America/Toronto")
AUTH = {"Authorization": "Bearer ci"}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(url):
    for _ in range(200):
        try:
            return httpx.get(url)
        except httpx.TransportError:
            time.sleep(0.05)
    raise AssertionError(f"{url} did not come up")


class Setup:
    def __init__(self, d):
        (d / "users").write_text("t:t")
        self.radicale = f"http://127.0.0.1:{free_port()}"
        (d / "config").write_text(f"[server]\nhosts={self.radicale[7:]}\n[auth]\ntype=htpasswd\nhtpasswd_filename={d}/users\n"
                                  f"htpasswd_encryption=plain\n[storage]\nfilesystem_folder={d}/data\n")
        self.processes = [subprocess.Popen([sys.executable, "-m", "radicale", "--config", str(d / "config")],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
        wait_for(self.radicale)
        port = free_port()
        self.bridge = f"http://127.0.0.1:{port}"
        self.processes.append(subprocess.Popen([BINARY], env={
            "PORT": str(port), "CALDAV_URL": self.radicale + "/", "CALDAV_USERNAME": "t", "CALDAV_PASSWORD": "t",
            "BRIDGE_TOKEN": "ci", "TZ": HOME.key}))
        wait_for(self.bridge + "/health")

    def dav(self, method, path, content=None, kind="application/xml"):
        r = httpx.request(method, f"{self.radicale}/t/{path}", content=content, auth=("t", "t"),
                          headers={"Content-Type": kind}, timeout=60)
        assert r.status_code < 300, (path, r.status_code, r.text, content)

    def put(self, path, text):
        self.dav("PUT", path, text.replace("\n", "\r\n").encode(), "text/vcard" if path.endswith("vcf") else "text/calendar")

    def api(self, method, path, **kw):
        return httpx.request(method, self.bridge + path, headers=AUTH, timeout=120, **kw)

    def close(self):
        for p in reversed(self.processes):
            p.terminate()
            p.wait(10)


@pytest.fixture()
def s(tmp_path):
    setup = Setup(tmp_path)
    for name, prop in (("e", "VEVENT"), ("t", "VTODO")):
        setup.dav("MKCALENDAR", name + "/", f"""<?xml version="1.0"?><C:mkcalendar xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
<set><prop><displayname>É &amp; {name}</displayname><C:supported-calendar-component-set><C:comp name="{prop}"/></C:supported-calendar-component-set></prop></set></C:mkcalendar>""")
    yield setup
    setup.close()


def event(uid, lines, before="", after=""):
    return (f"BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:x\n{before}BEGIN:VEVENT\nUID:{uid}\nDTSTAMP:20260101T000000Z\n{lines}\n"
            f"END:VEVENT\n{after}END:VCALENDAR\n")


def test_smoke(s):
    r = subprocess.run([str(HERE / "smoke.sh")], env={**os.environ, "BRIDGE": s.bridge, "TOKEN": "ci"}, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_calendars_and_errors(s):
    rows = {c["id"]: c for c in s.api("GET", "/calendars").json()["calendars"]}
    assert rows["e"] == {"id": "e", "name": "É & e", "events": True, "todos": False}
    assert httpx.get(s.bridge + "/calendars").status_code == 401
    assert s.api("GET", "/nope").status_code == 404
    assert s.api("DELETE", "/events").status_code == 405
    for bad in ("days=0", "days=367", "days=x", "past=-1", "birthdays=maybe"):
        assert s.api("GET", "/events?" + bad).status_code == 422
    assert s.api("POST", "/events", json={"title": "x", "start": "garbage"}).status_code == 422
    assert s.api("POST", "/events", content="{").status_code == 422


DAYS = "MO TU WE TH FR SA SU".split()


def random_event(r, i):
    kind = r.choice(["day", "utc", "tz", "tz", "tz", "float"])
    zone = r.choice(["America/Toronto", "Europe/Berlin", "Asia/Kolkata", "America/Sao_Paulo", "Australia/Lord_Howe"])
    today = dt.date.today()
    # Not between 01:00 and 04:00: on days the clock skips those, the library reports times that do not exist.
    start = dt.datetime.combine(today + dt.timedelta(days=r.randint(-800, 200)), dt.time(r.choice([0, *range(4, 24)]), r.choice([0, 15, 59])))

    def val(name, x):
        if kind == "day":
            return f"{name};VALUE=DATE:{x:%Y%m%d}"
        return {"utc": f"{name}:{x:%Y%m%dT%H%M%S}Z", "tz": f"{name};TZID={zone}:{x:%Y%m%dT%H%M%S}", "float": f"{name}:{x:%Y%m%dT%H%M%S}"}[kind]

    length = dt.timedelta(days=r.choice([1, 1, 2, 5])) if kind == "day" else dt.timedelta(minutes=r.choice([30, 60, 90, 600, 1500, 4000]))
    lines = [val("DTSTART", start)]
    if r.random() < 0.7:
        lines.append(val("DTEND", start + length))
    freq = r.choice(["DAILY", "WEEKLY", "WEEKLY", "MONTHLY", "MONTHLY", "YEARLY", "YEARLY"])
    rule = [f"FREQ={freq}"]
    if r.random() < 0.4:
        rule.append(f"INTERVAL={r.randint(1, 4)}")
    rule += {
        "DAILY": [[], [], ["BYDAY=MO,TU,WE,TH,FR"], ["BYMONTH=2,6,12"]],
        "WEEKLY": [[], ["BYDAY=" + ",".join(r.sample(DAYS, r.randint(1, 4)))], ["BYDAY=SU,MO", "WKST=SU"], ["BYDAY=SU,TU", "WKST=MO"]],
        "MONTHLY": [[], ["BYDAY=" + r.choice(["1", "2", "-1", "-2", "+4"]) + r.choice(DAYS)], ["BYMONTHDAY=" + r.choice(["15", "31", "-1", "10,20,30"])],
                    ["BYDAY=MO,TU,WE,TH,FR", "BYSETPOS=" + r.choice(["1", "-1", "2", "1,-1"])], ["BYDAY=FR", "BYMONTHDAY=13"]],
        "YEARLY": [[], ["BYMONTH=2,8"], [f"BYMONTH={r.randint(1, 12)}", "BYDAY=" + r.choice(["1", "-1", "3"]) + r.choice(DAYS)],
                   ["BYYEARDAY=" + r.choice(["1", "100", "-1"])], ["BYWEEKNO=" + r.choice(["1", "20", "53", "-1"]), "BYDAY=MO"], ["BYDAY=" + r.choice(["20MO", "-1SU"])]],
    }[freq][r.randrange(4)]
    end = r.random()
    if end < 0.25:
        rule.append(f"COUNT={r.randint(1, 60)}")
    elif end < 0.5:
        until = start + dt.timedelta(days=r.randint(0, 900))
        rule.append("UNTIL=" + (f"{until:%Y%m%d}" if kind == "day" else f"{until:%Y%m%dT%H%M%S}" + ("" if kind == "float" else "Z")))
    lines.append("RRULE:" + ";".join(rule))
    near = []
    for o in rrulestr(";".join(x.rstrip("Z") if x.startswith("UNTIL") else x for x in rule), dtstart=start):
        if o.date() > today + dt.timedelta(days=60):
            break
        if o.date() > today - dt.timedelta(days=60):
            near.append(o)
    after = ""
    if near and r.random() < 0.5:
        lines += [val("EXDATE", o) for o in r.sample(near, min(len(near), 2))]
    if near and r.random() < 0.5:
        o = r.choice(near)
        moved = o + dt.timedelta(days=r.randint(-3, 3))
        after = event(f"u{i}", "\n".join([val("RECURRENCE-ID", o), val("DTSTART", moved), val("DTEND", moved + length), f"SUMMARY:moved {i}"]))
        after = after[after.index("BEGIN:VEVENT"):after.index("END:VCALENDAR")]
    return event(f"u{i}", "\n".join([*lines, f"SUMMARY:e{i}"]), after=after)


def iso(value):
    if not isinstance(value, dt.datetime):
        return value.isoformat()
    return (value if value.tzinfo else value.replace(tzinfo=HOME)).astimezone(HOME).isoformat()


@pytest.mark.parametrize("seed", range(4))
def test_recurrence_matches_reference_library(s, seed):
    r = random.Random(seed)
    sources = [random_event(r, i) for i in range(80)]
    for i, text in enumerate(sources):
        s.put(f"e/u{i}.ics", text)
    today = dt.datetime.now(HOME).replace(hour=0, minute=0, second=0, microsecond=0)
    for past, days in ((40, 40), (0, 366), (0, 1)):
        begin, end = today - dt.timedelta(days=past), today + dt.timedelta(days=days)
        rows = s.api("GET", f"/events?past={past}&days={days}").json()["events"]
        got = {}
        for e in rows:
            got.setdefault(e["uid"], set()).add((e["start"], e["end"], e["title"]))
        for i, text in enumerate(sources):
            want = {(iso(o["DTSTART"].dt), iso(o["DTEND"].dt), str(o["SUMMARY"]))
                    for o in recurring_ical_events.of(icalendar.Calendar.from_ical(text)).between(begin, end)}
            assert got.get(f"u{i}", set()) == want, text
        starts = [dt.datetime.fromisoformat(e["start"]).timestamp() if "T" in e["start"]
                  else dt.datetime.combine(dt.date.fromisoformat(e["start"]), dt.time(), HOME).timestamp() for e in rows]
        assert starts == sorted(starts)


ZONE = """BEGIN:VTIMEZONE
TZID:Office Time
BEGIN:STANDARD
DTSTART:20001029T030000
TZOFFSETFROM:+0300
TZOFFSETTO:+0200
RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU
END:STANDARD
BEGIN:DAYLIGHT
DTSTART:20000326T020000
TZOFFSETFROM:+0200
TZOFFSETTO:+0300
RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU
END:DAYLIGHT
END:VTIMEZONE
"""


@pytest.mark.parametrize("tzid,day,start", [
    ("Office Time", "20300701", "2030-07-01T03:00:00-04:00"),
    ("Office Time", "20300115", "2030-01-15T03:00:00-05:00"),
    ('"/mozilla.org/20050126_1/Europe/Berlin"', "20300701", "2030-07-01T04:00:00-04:00"),
    ("US/Pacific", "20300701", "2030-07-01T13:00:00-04:00"),
    ("Nowhere", "20300701", "2030-07-01T10:00:00-04:00"),
])
def test_zone_names(s, tzid, day, start):
    s.put("e/z.ics", event("z", f"DTSTART;TZID={tzid}:{day}T100000\nSUMMARY:z", before=ZONE if "Office" in tzid else ""))
    assert s.api("GET", "/event?key=e/z").json()["start"] == start


def test_editing_keeps_everything_else(s):
    body = ("DTSTART;TZID=Europe/Berlin:20300701T100000\nDURATION:PT8H\nSUMMARY:old\nCATEGORIES:A,B\nX-CUSTOM;P=\"a;b:c\":keep\\, me\n"
            "ORGANIZER;CN=\"Müller, Jörg\":mailto:j@example.org\nBEGIN:VALARM\nACTION:DISPLAY\nTRIGGER:-PT10M\nEND:VALARM")
    s.put("e/k.ics", event("k@x", body))
    title = "long, title; with \\ and ünïcode 🎂 " * 5
    e = s.api("PATCH", "/events/e/k%40x", json={"title": title, "start": "2030-07-02 09:00", "description": "a\nb"}).json()
    assert e["title"] == title and e["description"] == "a\nb"
    assert (e["start"], e["end"]) == ("2030-07-02T09:00:00-04:00", "2030-07-02T17:00:00-04:00")
    raw = httpx.get(f"{s.radicale}/t/e/k.ics", auth=("t", "t")).content
    assert max(map(len, raw.split(b"\r\n"))) <= 75
    ev = icalendar.Calendar.from_ical(raw).walk("VEVENT")[0]
    assert str(ev["SUMMARY"]) == title and str(ev["X-CUSTOM"]) == "keep\\, me" and ev["X-CUSTOM"].params["P"] == "a;b:c"
    assert ev["ORGANIZER"].params["CN"] == "Müller, Jörg" and len(ev.walk("VALARM")) == 1


def test_event_without_end_can_be_moved(s):
    s.put("e/n.ics", event("n", "DTSTART:20300110T080000\nSUMMARY:n"))
    assert s.api("GET", "/event?key=e/n").json()["timeLabel"] == "08:00"
    assert s.api("PATCH", "/events/e/n", json={"start": "2030-02-01 09:00"}).json()["timeLabel"] == "09:00 – 10:00"


def test_birthdays(s):
    s.dav("MKCOL", "ab/", """<?xml version="1.0"?><create xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:carddav"><set><prop><resourcetype>
<collection/><C:addressbook/></resourcetype></prop></set></create>""")
    cards = {"a": "FN:Ana\\, Jr\nBDAY:1990-05-15", "b": "FN:B\nBDAY:--0229", "c": "FN:C\nBDAY;X-APPLE-OMIT-YEAR=1604:1604-03-04",
             "d": "FN:\nN:Silva;João;;;\nitem1.BDAY:20000606T000000Z", "e": "FN:E\nBDAY:circa 1800", "f": "FN:F"}
    for uid, card in cards.items():
        s.put(f"ab/{uid}.vcf", f"BEGIN:VCARD\nVERSION:3.0\nUID:{uid}\n{card}\nEND:VCARD\n")
    rows = {e["uid"]: e for e in s.api("GET", "/events?days=366").json()["events"]}
    assert set(rows) == set("abcd")
    year = int(rows["a"]["start"][:4])
    assert rows["a"]["title"] == f"🎂 Ana, Jr ({year - 1990})" and rows["a"]["start"][5:] == "05-15"
    assert rows["b"]["title"] == "🎂 B" and rows["b"]["start"][5:] in ("02-28", "02-29")
    assert rows["c"]["title"] == "🎂 C" and "João Silva" in rows["d"]["title"]
    assert all(e["birthday"] and e["timeLabel"] == "Birthday" and e["calendar"] == "birthdays" for e in rows.values())
    assert s.api("GET", "/events?days=366&birthdays=false").json()["events"] == []


def test_todo_order(s):
    todos = {"late": "DUE;VALUE=DATE:20300101", "soon": "DUE;VALUE=DATE:20290101\nPRIORITY:9", "urgent": "DUE;VALUE=DATE:20290101\nPRIORITY:1",
             "undated": "PRIORITY:1", "done": "STATUS:COMPLETED\nCOMPLETED:20260101T000000Z", "cancelled": "STATUS:CANCELLED"}
    for uid, lines in todos.items():
        s.put(f"t/{uid}.ics", event(uid, lines + f"\nSUMMARY:{uid}").replace("VEVENT", "VTODO"))
    r = s.api("GET", "/todos").json()
    assert [t["uid"] for t in r["todos"]] == ["urgent", "soon", "late", "undated"] and r["open"] == 4
    assert s.api("GET", "/todos?includeCompleted=true").json()["todos"][-1]["uid"] == "done"


def test_wrong_password_is_reported(s, tmp_path):
    port = free_port()
    p = subprocess.Popen([BINARY], env={"PORT": str(port), "CALDAV_URL": s.radicale, "CALDAV_USERNAME": "t", "CALDAV_PASSWORD": "no", "BRIDGE_TOKEN": "ci"})
    try:
        wait_for(f"http://127.0.0.1:{port}/health")
        r = httpx.get(f"http://127.0.0.1:{port}/calendars", headers=AUTH, timeout=30)
        assert r.status_code == 502 and "password" in r.json()["detail"]
        assert subprocess.run([BINARY, "--health"], env={"PORT": str(port)}).returncode == 0
    finally:
        p.terminate()
        assert p.wait(5) == 0
    assert subprocess.run([BINARY, "--health"], env={"PORT": str(port)}).returncode == 1


def test_bad_settings_are_explained():
    good = {"CALDAV_URL": "http://x/", "CALDAV_USERNAME": "t", "CALDAV_PASSWORD": "t", "BRIDGE_TOKEN": "x"}
    for change, word in (({"CALDAV_URL": ""}, "CALDAV_URL"), ({"CALDAV_URL": "ftp://x"}, "CALDAV_URL"), ({"TZ": "Mars/Base"}, "TZ")):
        r = subprocess.run([BINARY], env={**good, **change}, capture_output=True, text=True, timeout=10)
        assert r.returncode == 1 and word in r.stderr
