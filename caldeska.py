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
TICK_SECONDS = 0.5
SCROLL_PAUSE_TICKS = int(round(5.0 / TICK_SECONDS))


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


def build_display_rows(
    events: list[dict[str, Any]], now: datetime
) -> tuple[tuple[str, str], tuple[str, str]]:
    """Return ((curr_name, curr_clock), (next_name, next_time)) for the 16x2 LCD."""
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
        curr_title = timed_ongoing[0][2]
    elif allday_ongoing:
        curr_title = allday_ongoing[0]
    else:
        curr_title = "Free"

    if upcoming:
        next_start, _next_end, next_title = upcoming[0]
        row2 = (next_title, f"{next_start:%H:%M}")
    else:
        row2 = ("No More Events", "")

    return (curr_title, clock_str), row2


def scroll_window(text: str, width: int, tick: int) -> str:
    """Return a width-char slice of text, pausing 5s at start before scrolling."""
    if width <= 0:
        return ""
    if len(text) <= width:
        return text.ljust(width)

    padded = text + SCROLL_GAP
    cycle = len(padded)
    period = cycle + max(0, SCROLL_PAUSE_TICKS - 1)
    step = tick % period
    offset = 0 if step < SCROLL_PAUSE_TICKS else (step - SCROLL_PAUSE_TICKS + 1) % cycle
    doubled = padded + padded
    return doubled[offset : offset + width]


def render_row(left: str, right: str, tick: int) -> tuple[str, bool]:
    """Render a 16-char LCD row, scrolling only the left name if it overflows."""
    if right:
        name_width = LCD_COLS - len(right) - 1
        needs_scroll = len(left) > name_width
        left_win = scroll_window(left, name_width, tick)
        return f"{left_win} {right}"[:LCD_COLS].ljust(LCD_COLS), needs_scroll

    needs_scroll = len(left) > LCD_COLS
    return scroll_window(left, LCD_COLS, tick), needs_scroll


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
    last_sent_state: tuple[str, str, str] | None = None
    last_sync = 0.0
    last_fetch = 0.0
    last_wall_ts = time.time()
    events: list[dict[str, Any]] = []
    row1 = ("CalDeska Syncing", "")
    row2 = ("", "")
    tick1 = 0
    tick2 = 0
    last_dry_rendered: tuple[str, str] | None = None

    print("CalDeska running. Press Ctrl+C to stop.")

    try:
        while True:
            now_wall_ts = time.time()
            woke_from_sleep = (now_wall_ts - last_wall_ts) > 10.0
            last_wall_ts = now_wall_ts
            now = datetime.now().astimezone()

            fetch_ok = True
            if woke_from_sleep or last_fetch == 0.0 or (time.monotonic() - last_fetch >= args.poll_seconds):
                try:
                    events = fetch_todays_events(service, args.calendar, now)
                    last_fetch = time.monotonic()
                except Exception as exc:
                    print(f"Calendar fetch error: {exc}", file=sys.stderr)
                    row1 = ("Sync Error", "")
                    row2 = (sanitize_lcd(str(exc)), "")
                    tick1 = 0
                    tick2 = 0
                    fetch_ok = False

            if fetch_ok:
                new_r1, new_r2 = build_display_rows(events, now)
                if new_r1[0] != row1[0]:
                    tick1 = 0
                if new_r2 != row2:
                    tick2 = 0
                row1, row2 = new_r1, new_r2

            curr_name = row1[0][:63]
            next_name = row2[0][:63]
            next_time = row2[1]
            state = (curr_name, next_name, next_time)

            if args.dry_run:
                v1, scroll1 = render_row(row1[0], row1[1], tick1)
                v2, scroll2 = render_row(row2[0], row2[1], tick2)
                if (v1, v2) != last_dry_rendered:
                    print(f"[{v1}] / [{v2}]")
                    last_dry_rendered = (v1, v2)
                if scroll1 or scroll2:
                    tick1 = (tick1 + 1) if scroll1 else 0
                    tick2 = (tick2 + 1) if scroll2 else 0
                    time.sleep(TICK_SECONDS)
                else:
                    tick1 = 0
                    tick2 = 0
                    time.sleep(max(0.05, 1.0 - now.microsecond / 1_000_000.0))
                continue

            if ser is None:
                port = args.port or detect_serial_port()
                if port:
                    try:
                        ser = open_serial(port, args.baud)
                        print(f"Connected to {port}")
                        last_sync = 0.0
                    except serial.SerialException as exc:
                        print(f"Serial open error on {port}: {exc}", file=sys.stderr)
                        ser = None

            needs_sync = (
                woke_from_sleep
                or last_sync == 0.0
                or state != last_sent_state
                or (time.monotonic() - last_sync >= args.poll_seconds)
            )

            if ser is not None and needs_sync:
                try:
                    if fetch_ok:
                        payload = f"SYNC|{now:%H:%M:%S}|{curr_name}|{next_name}|{next_time}\n"
                    else:
                        payload = f"{curr_name[:LCD_COLS]}|{next_name[:LCD_COLS]}\n"
                    ser.write(payload.encode("ascii", "replace"))
                    ser.flush()
                    last_sent_state = state
                    last_sync = time.monotonic()
                except serial.SerialException as exc:
                    print(f"Serial write error: {exc}", file=sys.stderr)
                    try:
                        ser.close()
                    except Exception:
                        pass
                    ser = None
                    last_sent_state = None
                    last_sync = 0.0

            secs_to_next_min = 60.0 - (now.second + now.microsecond / 1_000_000.0)
            secs_to_next_poll = max(0.5, args.poll_seconds - (time.monotonic() - last_fetch))
            time.sleep(max(0.5, min(5.0, secs_to_next_min, secs_to_next_poll)))
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        if ser is not None:
            ser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
