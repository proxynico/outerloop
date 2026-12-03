"""Calendar mirror: iCalendar reading, recurrence expansion and reconciliation.

Every event, person and address here is made up.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "capture/calendar/calendar-mirror"
UTC = timezone.utc
MARKER = {"marker_key": "calmirror", "marker_value": "source"}
CFG = {**MARKER, "target": {"calendar_id": "cal"}}


def load_module():
    loader = importlib.machinery.SourceFileLoader("calendar_mirror", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    loader.exec_module(module)
    return module


def stamp(offset_days, hour=None):
    moment = (datetime.now(UTC) + timedelta(days=offset_days)).replace(microsecond=0)
    if hour is not None:
        moment = moment.replace(hour=hour, minute=0, second=0)
    return moment.strftime("%Y%m%dT%H%M%SZ")


def vevent(uid, start, *, summary="Call", recurrence_id=None, alarms=2, link=True, people=(),
           modified=None, extra=()):
    body = "Meeting ID: 1 2 3"
    if link:
        body = "Join: https://teams.microsoft.com/meet/1?p=x\\n\\n" + body
    lines = [
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"SUMMARY:{summary}",
        "LOCATION:Microsoft Teams Meeting",
        f"DESCRIPTION:{body}",
        f"DTSTART:{start}" if ":" not in start else f"DTSTART;{start}",
        f"DTEND:{start}" if ":" not in start else f"DTEND;{start}",
    ]
    lines += list(people) + list(extra)
    if modified:
        lines.append(f"LAST-MODIFIED:{modified}")
    if recurrence_id:
        lines.append(f"RECURRENCE-ID:{recurrence_id}")
    for _ in range(alarms):
        lines += ["BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:Reminder", "TRIGGER:-PT15M", "END:VALARM"]
    lines.append("END:VEVENT")
    return "\r\n".join(lines)


class CalendarMirrorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load_module()
        cls.win_start = datetime.now(UTC) - timedelta(days=30)
        cls.win_end = datetime.now(UTC) + timedelta(days=30)

    def desired(self, *blocks, zone=UTC):
        raw = f"\r\n{self.m.RECORD_SEP}\r\n".join(blocks)
        return self.m.build_desired(self.m.parse_vevents(raw, zone), self.win_start, self.win_end)

    def test_nested_alarms_do_not_shadow_the_event_description(self):
        desired, problems = self.desired(vevent("a", stamp(1)))
        self.assertEqual([], problems)
        self.assertEqual(1, len(desired))
        body = desired[0]["description"]
        self.assertNotEqual("Reminder", body)
        self.assertIn("https://teams.microsoft.com/meet/1?p=x", body)
        self.assertIn("\n", body, "line breaks survive")

    def test_a_recurrence_exception_carries_the_description_too(self):
        moved = stamp(2)
        desired, problems = self.desired(
            vevent("b", stamp(1)),
            vevent("b", moved, summary="Call (moved)", recurrence_id=moved),
        )
        self.assertEqual([], problems)
        self.assertEqual({"Call", "Call (moved)"}, {item["summary"] for item in desired})
        for item in desired:
            self.assertIn("teams.microsoft.com", item["description"])

    def test_the_location_becomes_the_join_link(self):
        desired, _ = self.desired(vevent("e", stamp(1)))
        self.assertEqual("https://teams.microsoft.com/meet/1?p=x", desired[0]["location"])

    def test_a_meeting_without_a_link_keeps_its_location_text(self):
        desired, _ = self.desired(vevent("f", stamp(1), link=False))
        self.assertEqual("Microsoft Teams Meeting", desired[0]["location"])

    def test_html_join_link_is_recovered_without_markup(self):
        raw = vevent("html", stamp(1), link=False) + self.m.HTML_SEP
        raw += '<a href="https://teams.microsoft.com/l/meetup-join/example?a=1&amp;b=2">Join now</a>'
        desired, _ = self.desired(raw)
        self.assertEqual("https://teams.microsoft.com/l/meetup-join/example?a=1&b=2", desired[0]["location"])

    def test_the_guest_list_is_written_into_the_body_not_invited(self):
        desired, _ = self.desired(vevent("g", stamp(1), people=[
            'ORGANIZER;CN="Dana Reyes":mailto:dana.reyes@contoso-foods.example',
            'ATTENDEE;CN="Sam Lee":mailto:sam.lee@northwind-lines.example',
            'ATTENDEE;CN="Sam Lee":mailto:sam.lee@northwind-lines.example',
            "ATTENDEE:mailto:ops@northwind-lines.example",
        ]))
        body = desired[0]["description"]
        self.assertTrue(body.startswith("Attendees: "), body[:60])
        self.assertIn("Dana Reyes <dana.reyes@contoso-foods.example>", body)
        self.assertIn("ops@northwind-lines.example", body)
        self.assertEqual(1, body.count("sam.lee@northwind-lines.example"), "duplicates collapse")
        self.assertIn("Meeting ID: 1 2 3", body, "the original body survives underneath")

    def test_a_company_wide_guest_list_fits_google_and_keeps_the_link(self):
        guests = [f'ATTENDEE;CN="Guest {n}":mailto:guest{n}@contoso-foods.example' for n in range(300)]
        desired, _ = self.desired(vevent("big", stamp(1), people=guests))
        body = desired[0]["description"]
        self.assertLessEqual(len(body), 8192, "Google cuts a longer description, so the copy would never match")
        self.assertIn("and 275 more", body)
        self.assertIn("https://teams.microsoft.com/meet/1?p=x", body)
        self.assertEqual("https://teams.microsoft.com/meet/1?p=x", desired[0]["location"])

    def test_a_guest_list_that_fits_is_written_in_full(self):
        guests = [f'ATTENDEE;CN="Guest {n}":mailto:guest{n}@contoso-foods.example' for n in range(30)]
        desired, _ = self.desired(vevent("fits", stamp(1), people=guests))
        body = desired[0]["description"]
        self.assertIn("guest29@contoso-foods.example", body, "a copy that already matched Google must not change")
        self.assertNotIn("more", body)

    def test_event_text_is_bound_to_its_flag(self):
        sent = []
        original = self.m.gog
        self.addCleanup(setattr, self.m, "gog", original)
        self.m.gog = lambda _cfg, *args, **_kwargs: sent.extend(args)
        desired, _ = self.desired(vevent("d", stamp(1), summary="-x marks it"))
        item = dict(desired[0], description="-----Original appointment-----\nFrom: someone")
        self.m.write_event(CFG, item)
        for flag in ("--summary", "--location", "--description"):
            bound = [arg for arg in sent if arg.startswith(f"{flag}=")]
            self.assertEqual(1, len(bound), f"{flag} must bind its value with =, got {sent}")
        self.assertNotIn(item["description"], sent, "an unbound value becomes its own argv element")

    def google_copy(self, item, *, linked=True, marked=True):
        props = {"calmirror": "source"} if marked else {}
        if linked:
            props.update({k: item[k] for k in ("source_key", "source_uid", "source_instance")})
        return {
            "id": "google-existing", "summary": item["summary"],
            "start": {"dateTime": self.m.rfc3339(item["start"])},
            "end": {"dateTime": self.m.rfc3339(item["end"])},
            "location": item["location"], "description": item["description"],
            "extendedProperties": {"private": props},
        }

    def plan(self, desired, existing):
        return self.m.reconcile_plan(MARKER, desired, existing)

    def test_legacy_adoption_and_rescheduling_keep_the_google_id(self):
        items, _ = self.desired(vevent("stable", stamp(1)))
        old = self.google_copy(items[0], linked=False)
        self.assertEqual([("update", "google-existing")], [(a, i) for a, i, _ in self.plan(items, [old])])
        linked = self.google_copy(items[0])
        self.assertEqual([], self.plan(items, [linked]))
        moved, _ = self.desired(vevent("stable", stamp(3)))
        self.assertEqual(items[0]["source_key"], moved[0]["source_key"])
        self.assertEqual([("update", "google-existing")], [(a, i) for a, i, _ in self.plan(moved, [linked])])

    def test_a_moved_occurrence_and_a_fresh_invite_for_the_same_slot_mirror_once(self):
        slot = stamp(1)
        desired, problems = self.desired(
            vevent("monthly", slot, summary="Northwind / Contoso call", recurrence_id=stamp(-6), modified=stamp(-2)),
            vevent("one-off", slot, summary="Northwind / Contoso  call", modified=stamp(-1)),
        )
        self.assertEqual([], problems)
        self.assertEqual(["one-off"], [item["source_uid"] for item in desired])

    def test_equally_edited_entries_keep_the_same_copy_in_either_order(self):
        slot = stamp(1)
        first, second = vevent("x", slot), vevent("y", slot)
        kept = {self.desired(first, second)[0][0]["source_uid"], self.desired(second, first)[0][0]["source_uid"]}
        self.assertEqual(1, len(kept))

    def test_different_meetings_in_the_same_slot_both_mirror(self):
        slot = stamp(1)
        desired, _ = self.desired(vevent("a", slot, summary="Northwind call"), vevent("b", slot, summary="Contoso call"))
        self.assertEqual({"a", "b"}, {item["source_uid"] for item in desired})

    def test_moved_recurring_exception_uses_original_occurrence_identity(self):
        original = stamp(1)
        before, _ = self.desired(vevent("series", original, recurrence_id=original))
        after, _ = self.desired(vevent("series", stamp(2), recurrence_id=original))
        self.assertEqual(before[0]["source_key"], after[0]["source_key"])
        self.assertNotEqual(before[0]["start"], after[0]["start"])

    def test_cancellation_only_deletes_marked_copy_after_creating_new_one(self):
        old, _ = self.desired(vevent("cancelled", stamp(1)))
        new, _ = self.desired(vevent("new", stamp(3), summary="Another call"))
        unmarked = dict(self.google_copy(old[0], marked=False), id="personal-event")
        self.assertEqual([("create", None), ("delete", "google-existing")],
                         [(a, i) for a, i, _ in self.plan(new, [self.google_copy(old[0]), unmarked])])

    def test_duplicate_legacy_matches_and_guest_bearing_copies_stop_reconciliation(self):
        items, _ = self.desired(vevent("a", stamp(1)))
        old = self.google_copy(items[0], linked=False)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.plan(items, [old, dict(old, id="other")])
        with self.assertRaisesRegex(ValueError, "attendees"):
            self.plan(items, [dict(old, attendees=[{"email": "someone@example.org"}])])

    def test_partial_source_is_not_treated_as_a_cancellation(self):
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.m.parse_vevents("BEGIN:VEVENT\nSUMMARY:Broken\nEND:VEVENT")

    def test_update_clears_removed_fields_and_never_sends_invitations(self):
        items, _ = self.desired(vevent("a", stamp(1)))
        sent = []
        original = self.m.gog
        self.addCleanup(setattr, self.m, "gog", original)
        self.m.gog = lambda _cfg, *args, **_kwargs: sent.extend(args)
        self.m.write_event(CFG, dict(items[0], location="", description=""), "google-existing")
        self.assertEqual(["update", "cal", "google-existing"], sent[:3])
        self.assertIn("--location=", sent)
        self.assertIn("--description=", sent)
        self.assertEqual("none", sent[sent.index("--send-updates") + 1])
        self.assertNotIn("--attendees", sent)

    # Recurrence expansion

    def test_weekly_series_expands_inside_the_window_minus_exdates(self):
        start = datetime.now(UTC).replace(hour=9, minute=0, second=0, microsecond=0) - timedelta(days=21)
        skipped = start + timedelta(weeks=4)
        fmt = "%Y%m%dT%H%M%SZ"
        desired, problems = self.desired(vevent("weekly", start.strftime(fmt), summary="Weekly ops", extra=[
            "RRULE:FREQ=WEEKLY;COUNT=10", f"EXDATE:{skipped.strftime(fmt)}"]))
        self.assertEqual([], problems)
        starts = [item["start"] for item in desired]
        self.assertNotIn(skipped, starts)
        self.assertTrue(all(self.win_start <= s <= self.win_end for s in starts))
        expected = [start + timedelta(weeks=n) for n in range(10)
                    if self.win_start <= start + timedelta(weeks=n) <= self.win_end
                    and start + timedelta(weeks=n) != skipped]
        self.assertEqual(expected, starts)
        self.assertEqual(len(starts), len({item["source_key"] for item in desired}))

    def test_local_until_with_a_zoned_start_is_read_as_that_zone(self):
        start = (datetime.now(UTC) + timedelta(days=1)).strftime("%Y%m%d") + "T090000"
        until = (datetime.now(UTC) + timedelta(days=3)).strftime("%Y%m%d") + "T090000"
        desired, problems = self.desired(vevent("daily", f"TZID=Pacific Standard Time:{start}", extra=[
            f"RRULE:FREQ=DAILY;UNTIL={until}"]))
        self.assertEqual([], problems)
        self.assertEqual(3, len(desired))
        self.assertEqual(ZoneInfo("America/Los_Angeles"), desired[0]["start"].tzinfo)

    def test_all_day_series_with_date_until_and_exdate(self):
        first = date.today() + timedelta(days=1)
        fmt = "%Y%m%d"
        desired, problems = self.desired(vevent("allday", f"VALUE=DATE:{first.strftime(fmt)}", extra=[
            f"RRULE:FREQ=DAILY;UNTIL={(first + timedelta(days=3)).strftime(fmt)}",
            f"EXDATE;VALUE=DATE:{(first + timedelta(days=1)).strftime(fmt)}"]))
        self.assertEqual([], problems)
        days = [self.m.desired_fields(item)[1] for item in desired]
        self.assertEqual([(first + timedelta(days=n)).isoformat() for n in (0, 2, 3)], days)
        self.assertTrue(all(item["all_day"] for item in desired))

    def test_unsupported_rule_is_reported_not_mirrored(self):
        desired, problems = self.desired(vevent("bad", stamp(1), extra=["RRULE:FREQ=SOMETIMES"]))
        self.assertEqual([], desired)
        self.assertEqual(1, len(problems))
        self.assertIn("unsupported rule", problems[0])

    def test_floating_time_uses_the_configured_zone(self):
        start = (datetime.now(UTC) + timedelta(days=2)).strftime("%Y%m%d") + "T090000"
        zone = ZoneInfo("Asia/Tokyo")
        desired, _ = self.desired(vevent("floating", start), zone=zone)
        self.assertEqual(zone, desired[0]["start"].tzinfo)
        self.assertEqual(9, desired[0]["start"].hour)

    def test_unknown_timezone_is_an_error_not_a_guess(self):
        start = (datetime.now(UTC) + timedelta(days=2)).strftime("%Y%m%d") + "T090000"
        with self.assertRaises(self.m.Skip):
            self.m.parse_vevents(vevent("tz", f"TZID=Atlantis Standard Time:{start}"))

    def test_timezone_aliases_map_custom_names(self):
        start = (datetime.now(UTC) + timedelta(days=2)).strftime("%Y%m%d") + "T090000"
        events = self.m.parse_vevents(vevent("tz", f"TZID=Head Office:{start}"), UTC, {"Head Office": "Europe/Paris"})
        self.assertEqual(ZoneInfo("Europe/Paris"), events[0]["dtstart"].tzinfo)

    def test_ics_file_records_keep_their_timezone_blocks(self):
        text = ("BEGIN:VCALENDAR\r\nBEGIN:VTIMEZONE\r\nTZID:Office\r\nX-ENTOURAGE-CFTIMEZONE:Europe/Berlin\r\n"
                "END:VTIMEZONE\r\n" + vevent("one", "TZID=Office:" + stamp(1)[:-1]) + "\r\n"
                + vevent("two", stamp(2)) + "\r\nEND:VCALENDAR\r\n")
        events = self.m.parse_vevents(self.m.split_calendar(text))
        self.assertEqual(["one", "two"], [e["uid"] for e in events])
        self.assertEqual(ZoneInfo("Europe/Berlin"), events[0]["dtstart"].tzinfo)


    def test_a_cut_off_file_stops_before_any_write(self):
        text = "BEGIN:VCALENDAR\r\n" + vevent("one", stamp(1)) + "\r\n" + vevent("two", stamp(2)).rsplit("END:VEVENT", 1)[0]
        with self.assertRaises(self.m.Skip):
            self.m.split_calendar(text)


FAKE_GOG = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
args = args[args.index("calendar") + 1:]
with open(os.environ["FAKE_GOG_LOG"], "a") as log:
    log.write(json.dumps(args) + "\n")
if args[0] == "calendars":
    print(json.dumps({"calendars": [{"id": "work-cal", "summary": os.environ.get("FAKE_GOG_SUMMARY", "Work")}]}))
elif args[0] == "events":
    print(json.dumps({"events": json.load(open(os.environ["FAKE_GOG_EVENTS"]))}))
else:
    print("{}")
'''


class CalendarMirrorRunTests(unittest.TestCase):
    """The whole run against .ics files and a stand-in for the Google command-line tool."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.work = Path(self.td.name)
        gog = self.work / "gog"
        gog.write_text(FAKE_GOG, encoding="utf-8")
        gog.chmod(0o755)
        (self.work / "export").mkdir()
        (self.work / "export" / "work.ics").write_text(
            "BEGIN:VCALENDAR\r\n" + vevent("one", stamp(1)) + "\r\n" + vevent("two", stamp(2), summary="Drawings")
            + "\r\nEND:VCALENDAR\r\n", encoding="utf-8")
        (self.work / "events.json").write_text("[]", encoding="utf-8")
        self.log = self.work / "gog.log"
        self.config = self.work / "config.json"
        self.config.write_text(json.dumps({
            "source": {"kind": "ics", "path": str(self.work / "export")},
            "target": {"gog": str(gog), "calendar_id": "work-cal", "calendar_summary": "Work"},
            "timezone": "UTC",
            "state_dir": str(self.work / "state"),
        }), encoding="utf-8")

    def tearDown(self):
        self.td.cleanup()

    def run_mirror(self, *args, summary="Work"):
        env = dict(os.environ, FAKE_GOG_LOG=str(self.log), FAKE_GOG_EVENTS=str(self.work / "events.json"),
                   FAKE_GOG_SUMMARY=summary)
        return subprocess.run([sys.executable, str(SCRIPT), "--config", str(self.config), *args],
                              capture_output=True, text=True, env=env)

    def calls(self):
        return [json.loads(line)[0] for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_dry_run_plans_and_writes_nothing(self):
        proc = self.run_mirror("--dry-run")
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertIn("operations=2", proc.stdout)
        self.assertEqual(["calendars", "events"], self.calls())

    def test_run_creates_each_occurrence(self):
        proc = self.run_mirror()
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertEqual(["calendars", "events", "create", "create"], self.calls())
        self.assertIn("'create': 2", proc.stdout)

    def test_wrong_target_calendar_stops_before_any_write(self):
        proc = self.run_mirror(summary="Personal")
        self.assertNotEqual(0, proc.returncode)
        self.assertIn("expected 'Work'", proc.stderr)
        self.assertEqual(["calendars"], self.calls())

    def test_unsupported_rule_stops_before_touching_google(self):
        (self.work / "export" / "bad.ics").write_text(
            vevent("bad", stamp(1), extra=["RRULE:FREQ=SOMETIMES"]), encoding="utf-8")
        proc = self.run_mirror()
        self.assertEqual(1, proc.returncode)
        self.assertIn("UNMIRRORED", proc.stderr)
        self.assertEqual([], self.calls())

    def test_unknown_timezone_stops_before_touching_google(self):
        start = (datetime.now(UTC) + timedelta(days=2)).strftime("%Y%m%d") + "T090000"
        (self.work / "export" / "tz.ics").write_text(
            vevent("tz", f"TZID=Atlantis Standard Time:{start}"), encoding="utf-8")
        proc = self.run_mirror()
        self.assertEqual(1, proc.returncode)
        self.assertIn("UNMIRRORED unmapped timezone", proc.stderr)
        self.assertEqual([], self.calls())

    def test_missing_target_setting_is_an_error(self):
        cfg = json.loads(self.config.read_text())
        cfg["target"]["calendar_summary"] = ""
        self.config.write_text(json.dumps(cfg))
        proc = self.run_mirror()
        self.assertNotEqual(0, proc.returncode)
        self.assertIn("calendar_summary", proc.stderr)


if __name__ == "__main__":
    unittest.main()
