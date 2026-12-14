#!/usr/bin/env python3
"""CalDeska: Sync current Google Calendar event to a 16x2 Arduino LCD over Serial."""

from __future__ import annotations

import argparse
import glob
import os
import sys
import time
import unicodedata
from datetime import date, datetime, time as dt_time, timedelta
from pathlib import Path
from typing import Any

import serial
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]
LCD_COLS = 16
SCROLL_GAP = "   "
SCROLL_PAUSE_TICKS = 4
TICK_SECONDS = 0.5


def sanitize_lcd(text: str) -> str:
    """Convert text to clean 7-bit ASCII safe for HD44780 16x2 LCDs."""
    normalized = unicodedata.normalize("NFKD", text)
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
    cleaned = ascii_only.replace("|", "/").replace("\r", " ").replace("\n", " ")
    return " ".join(cleaned.split())


def get_calendar_service(credentials_path: Path, token_path: Path):
    """Authenticate with Google Calendar API and return a service client."""
    creds: Credentials | None = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not credentials_path.exists():
                raise FileNotFoundError(
                    f"Missing {credentials_path}. Download OAuth Desktop credentials "
                    "from Google Cloud Console and save them there."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), SCOPES)
            creds = flow.run_local_server(port=0)
        token_path.write_text(creds.to_json(), encoding="utf-8")

    return build("calendar", "v3", credentials=creds, cache_discovery=False)


def parse_event_times(event: dict[str, Any], local_tz) -> tuple[bool, datetime, datetime] | None:
    """Parse Google Calendar event start/end into timezone-aware local datetimes."""
    start_info = event.get("start", {})
    end_info = event.get("end", {})

    if "dateTime" in start_info and "dateTime" in end_info:
        start_dt = datetime.fromisoformat(start_info["dateTime"]).astimezone(local_tz)
        end_dt = datetime.fromisoformat(end_info["dateTime"]).astimezone(local_tz)
        return False, start_dt, end_dt

    if "date" in start_info and "date" in end_info:
        start_d = date.fromisoformat(start_info["date"])
        end_d = date.fromisoformat(end_info["date"])
        start_dt = datetime.combine(start_d, dt_time.min, tzinfo=local_tz)
        end_dt = datetime.combine(end_d, dt_time.min, tzinfo=local_tz)
        return True, start_dt, end_dt

    return None


def format_remaining(delta: timedelta) -> str:
    """Format remaining duration compactly for a 16-char LCD line."""
    total_mins = max(1, int(delta.total_seconds() // 60))
    if total_mins < 60:
        return f"{total_mins}m"
    hours, mins = divmod(total_mins, 60)
    if mins == 0:
        return f"{hours}h"
    return f"{hours}h{mins:02d}"


def fetch_todays_events(service, calendar_id: str, now: datetime) -> list[dict[str, Any]]:
    """Fetch expanded events from start of today through end of today."""
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + timedelta(days=1)

    resp = (
        service.events()
        .list(
            calendarId=calendar_id,
            timeMin=day_start.isoformat(),
            timeMax=day_end.isoformat(),
            singleEvents=True,
            orderBy="startTime",
            fields="items(summary,status,start,end)",
        )
        .execute()
    )
    return [ev for ev in resp.get("items", []) if ev.get("status") != "cancelled"]


def format_train_row(label: str, right_text: str) -> str:
    """Format a static 16-char train-board row: '<label>    <right_text>'."""
    max_label = LCD_COLS - len(right_text) - 1
    trimmed = label[:max(0, max_label)]
    return f"{trimmed:<{LCD_COLS - len(right_text)}}{right_text}"


def build_display_lines(events: list[dict[str, Any]], now: datetime) -> tuple[str, str, bool]:
    """Choose what to show on Line 1 and Line 2 of the 16x2 LCD, plus whether a live clock is shown."""
    local_tz = now.tzinfo
    timed_ongoing: list[tuple[datetime, datetime, str]] = []
    allday_ongoing: list[str] = []
    upcoming: list[tuple[datetime, datetime, str]] = []

    for ev in events:
        parsed = parse_event_times(ev, local_tz)
        if not parsed:
            continue
        is_all_day, start_dt, end_dt = parsed
        title = sanitize_lcd(ev.get("summary") or "(No title)")

        if is_all_day:
            if start_dt <= now < end_dt:
                allday_ongoing.append(title)
        else:
            if start_dt <= now < end_dt:
                timed_ongoing.append((start_dt, end_dt, title))
            elif start_dt > now:
                upcoming.append((start_dt, end_dt, title))

    colon = ":" if (now.second % 2 == 0) else " "
    clock_str = f"{now:%H}{colon}{now:%M}"

    if timed_ongoing:
        start_dt, end_dt, title = timed_ongoing[0]
        time_range = f"{start_dt:%H:%M}-{end_dt:%H:%M}"
        rem = format_remaining(end_dt - now)
        line2 = format_train_row(time_range, rem)
        return title, line2, False

    if allday_ongoing:
        return allday_ongoing[0], format_train_row("All Day", clock_str), True

    if upcoming:
        start_dt, _end_dt, title = upcoming[0]
        line1 = format_train_row("Free", clock_str)
        line2 = format_train_row(title, f"{start_dt:%H:%M}")
        return line1, line2, True

    return "No More Events", f"{now:%a %b %d} {clock_str}", True


def scroll_window(text: str, tick: int) -> str:
    """Return a 16-char slice of text, smoothly scrolling if longer than 16 chars."""
    if len(text) <= LCD_COLS:
        return text.ljust(LCD_COLS)

    padded = text + SCROLL_GAP
    cycle = len(padded)
    step = tick % (cycle + SCROLL_PAUSE_TICKS)
    offset = 0 if step < SCROLL_PAUSE_TICKS else (step - SCROLL_PAUSE_TICKS) % cycle
    doubled = padded + padded
    return doubled[offset : offset + LCD_COLS]


def detect_serial_port() -> str | None:
    """Find the first likely Arduino USB serial port."""
    candidates = sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))
    return candidates[0] if candidates else None


def open_serial(port: str, baud: int) -> serial.Serial:
    """Open serial port and wait for Arduino Nano/Uno auto-reset."""
    ser = serial.Serial(port, baud, timeout=1)
    time.sleep(2.5)
    return ser


def parse_args() -> argparse.Namespace:
    base_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Sync Google Calendar to 16x2 Arduino LCD.")
    parser.add_argument("--port", default=os.environ.get("CALDESKA_PORT"), help="Serial port (default: auto-detect)")
    parser.add_argument("--baud", type=int, default=9600, help="Serial baud rate (default: 9600)")
    parser.add_argument("--calendar", default="primary", help="Google Calendar ID (default: primary)")
    parser.add_argument("--poll-seconds", type=int, default=60, help="Calendar refresh interval in seconds")
    parser.add_argument("--credentials", type=Path, default=base_dir / "credentials.json", help="Path to credentials.json")
    parser.add_argument("--token", type=Path, default=base_dir / "token.json", help="Path to token.json")
    parser.add_argument("--dry-run", action="store_true", help="Print LCD output in terminal without Arduino")
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    try:
        service = get_calendar_service(args.credentials, args.token)
    except Exception as exc:
        print(f"Auth error: {exc}", file=sys.stderr)
        return 1

    ser: serial.Serial | None = None
    last_sent: tuple[str, str] | None = None
    last_fetch = 0.0
    events: list[dict[str, Any]] = []
    line1_full = "CalDeska Syncing"
    line2_full = ""
    has_clock = False
    tick = 0

    print("CalDeska running. Press Ctrl+C to stop.")

    try:
        while True:
            now = datetime.now().astimezone()

            if time.monotonic() - last_fetch >= args.poll_seconds:
                try:
                    events = fetch_todays_events(service, args.calendar, now)
                    last_fetch = time.monotonic()
                except Exception as exc:
                    print(f"Calendar fetch error: {exc}", file=sys.stderr)
                    line1_full = "Sync Error"
                    line2_full = sanitize_lcd(str(exc))[:LCD_COLS]
                    has_clock = False
                else:
                    new_l1, new_l2, has_clock = build_display_lines(events, now)
                    if (new_l1, new_l2) != (line1_full, line2_full):
                        line1_full, line2_full = new_l1, new_l2
                        tick = 0
            else:
                new_l1, new_l2, has_clock = build_display_lines(events, now)
                if (new_l1, new_l2) != (line1_full, line2_full):
                    line1_full, line2_full = new_l1, new_l2
                    tick = 0

            v1 = scroll_window(line1_full, tick)
            v2 = line2_full[:LCD_COLS].ljust(LCD_COLS)

            if (v1, v2) != last_sent:
                if args.dry_run:
                    print(f"[{v1}] / [{v2}]")
                    last_sent = (v1, v2)
                else:
                    if ser is None:
                        port = args.port or detect_serial_port()
                        if port:
                            try:
                                ser = open_serial(port, args.baud)
                                print(f"Connected to {port}")
                            except serial.SerialException as exc:
                                print(f"Serial open error on {port}: {exc}", file=sys.stderr)
                                ser = None
                    if ser is not None:
                        try:
                            payload = f"{v1}|{v2}\n".encode("ascii", "replace")
                            ser.write(payload)
                            ser.flush()
                            last_sent = (v1, v2)
                        except serial.SerialException as exc:
                            print(f"Serial write error: {exc}", file=sys.stderr)
                            try:
                                ser.close()
                            except Exception:
                                pass
                            ser = None
                            last_sent = None

            needs_scroll = len(line1_full) > LCD_COLS
            if needs_scroll:
                tick += 1
                time.sleep(TICK_SECONDS)
            elif has_clock:
                tick = 0
                time.sleep(max(0.1, 1.0 - now.microsecond / 1_000_000.0))
            else:
                tick = 0
                secs_to_next_min = 60.0 - (now.second + now.microsecond / 1_000_000.0)
                secs_to_next_poll = max(0.5, args.poll_seconds - (time.monotonic() - last_fetch))
                time.sleep(max(0.5, min(secs_to_next_min, secs_to_next_poll)))
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        if ser is not None:
            ser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
