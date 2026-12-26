"""
Last.fm scrobble parsing and normalization helpers.
"""
import re
import unicodedata
from datetime import datetime, timedelta
from urllib.parse import unquote_plus, urlsplit

LASTFM_MONTH_ABBREVIATIONS = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"
)

MONTH_NAMES = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_RELATIVE_RE = re.compile(
    r"(a|an|\d+)\s+(seconds?|minutes?|hours?|days?)\s+ago"
)
_RELATIVE_DAY_RE = re.compile(
    r"(today|yesterday)(?:\s+at\s+|,\s*)(\d{1,2}):(\d{2})"
)
_MONTH_FIRST_RE = re.compile(
    r"([a-z]+)\s+(\d{1,2}),?\s+(\d{4}),?\s+(\d{1,2}):(\d{2})"
)
_DAY_FIRST_RE = re.compile(
    r"(\d{1,2})\s+([a-z]+)\s+(\d{4}),?\s+(\d{1,2}):(\d{2})"
)
_NO_YEAR_DAY_FIRST_RE = re.compile(
    r"(\d{1,2})\s+([a-z]+),?\s+(\d{1,2}):(\d{2})\s*(am|pm)?"
)
_NO_YEAR_MONTH_FIRST_RE = re.compile(
    r"([a-z]+)\s+(\d{1,2}),?\s+(\d{1,2}):(\d{2})\s*(am|pm)?"
)
_NUMERIC_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%d.%m.%Y %H:%M",
    "%d/%m/%Y %H:%M",
    "%m/%d/%Y %H:%M",
)

_NON_WORD_RE = re.compile(r"[^\w]", flags=re.UNICODE)

NUMBERED_PREFIX_RE = re.compile(r"^\s*\d+\s*[).]\s*")
_MARKDOWN_LINK_RE = re.compile(
    r'\[([^\]]*)\]\((https?://[^\s)]+)(?:\s+"[^"]*")?\)'
)


def _parse_scrobble_time(value, now_local):
    value = value.strip().strip("[]()")
    folded = value.casefold()

    if folded in {"now", "just now"}:
        return now_local

    if folded in {"less than a minute ago", "a few seconds ago"}:
        return now_local

    relative = _RELATIVE_RE.fullmatch(folded)
    if relative:
        amount = 1 if relative.group(1) in {"a", "an"} else int(relative.group(1))
        unit = relative.group(2).rstrip("s")
        return now_local - timedelta(**{unit + "s": amount})

    relative_day = _RELATIVE_DAY_RE.fullmatch(folded)
    if relative_day:
        day_name, hour, minute = relative_day.groups()
        days_ago = 1 if day_name == "yesterday" else 0
        day = (now_local - timedelta(days=days_ago)).date()
        return now_local.replace(
            year=day.year,
            month=day.month,
            day=day.day,
            hour=int(hour),
            minute=int(minute),
            second=0,
            microsecond=0
        )

    iso_value = (
        value[:-1] + "+00:00" if value.endswith("Z") else value
    )
    try:
        parsed = datetime.fromisoformat(iso_value)
        return parsed if parsed.tzinfo else parsed.astimezone()
    except ValueError:
        pass

    for date_format in _NUMERIC_FORMATS:
        try:
            return datetime.strptime(value, date_format).astimezone()
        except ValueError:
            continue

    month = None
    month_name = None
    day = year = hour = minute = ampm = ""
    month_first = _MONTH_FIRST_RE.fullmatch(folded)
    day_first = _DAY_FIRST_RE.fullmatch(folded)
    if month_first:
        month_name, day, year, hour, minute = month_first.groups()
        month = MONTH_NAMES.get(month_name)
    elif day_first:
        day, month_name, year, hour, minute = day_first.groups()
        month = MONTH_NAMES.get(month_name)
    else:
        month = None

    if month is not None:
        try:
            return datetime(
                int(year), month, int(day), int(hour), int(minute)
            ).astimezone()
        except ValueError:
            pass
    # Dates without a year, e.g. "12 Dec 2:03am" or "Dec 12 2:03am"
    no_year = _NO_YEAR_DAY_FIRST_RE.fullmatch(folded)
    if no_year is None:
        no_year = _NO_YEAR_MONTH_FIRST_RE.fullmatch(folded)
        if no_year is not None:
            month_name, day, hour, minute, ampm = no_year.groups()
        else:
            month_name = None
    else:
        day, month_name, hour, minute, ampm = no_year.groups()

    if month_name is not None:
        month = MONTH_NAMES.get(month_name)
        if month is not None:
            hour_int = int(hour)
            if ampm == "pm" and hour_int != 12:
                hour_int += 12
            elif ampm == "am" and hour_int == 12:
                hour_int = 0
            try:
                candidate = now_local.replace(
                    month=month,
                    day=int(day),
                    hour=hour_int,
                    minute=int(minute),
                    second=0,
                    microsecond=0,
                )
                if candidate > now_local:
                    candidate = candidate.replace(year=candidate.year - 1)
                return candidate
            except ValueError:
                pass

    return None


def _parse_lastfm_markdown_row(line, now_local):
    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
    timestamps = [
        _parse_scrobble_time(cell, now_local)
        for cell in cells
    ]
    timestamp = next(
        (value for value in timestamps if value is not None),
        None
    )
    if timestamp is None:
        return None

    track = None
    artist = None
    artist_slug = None
    album = None
    for cell in cells:
        for label, href in _MARKDOWN_LINK_RE.findall(cell):
            path_parts = [
                unquote_plus(part)
                for part in urlsplit(href).path.split("/")
                if part
            ]
            if not path_parts or path_parts[0] != "music":
                continue

            artist_parts = path_parts[1:]
            if "_" in artist_parts:
                marker_index = artist_parts.index("_")
                if label:
                    track = label
                artist_slug = "/".join(artist_parts[:marker_index])
            elif artist_parts:
                artist = label or artist_parts[0]
                if len(artist_parts) > 1:
                    album = "/".join(artist_parts[1:])

    artist = artist or artist_slug
    if track and artist:
        return track, artist, album, timestamp
    return None


def parse_custom_scrobbles(text, now=None):
    now_local = (now or datetime.now().astimezone()).astimezone()

    parsed_tracks = []
    seen_relative = {}

    def parse_time_with_dedup(value):
        ts = _parse_scrobble_time(value, now_local)
        if ts is None:
            return None
        stripped = value.strip().strip("[]()").casefold()
        is_relative = bool(_RELATIVE_RE.fullmatch(stripped)) or stripped in {
            "now", "just now",
            "less than a minute ago", "a few seconds ago",
        }
        if not is_relative:
            return ts
        count = seen_relative.get(stripped, 0)
        seen_relative[stripped] = count + 1
        if count:
            ts = ts - timedelta(minutes=count)
        return ts

    def make_track(fields, timestamp, prefer_last_fields=False,
                   fields_are_numbered=False):
        values = [
            field.strip()
            for field in fields
            if field.strip().casefold() not in {
                "track", "track name", "title", "name", "artist", "album",
                "date", "played at", "love this track", "buy", "more",
                "play track"
            }
        ]
        if values:
            values[0] = NUMBERED_PREFIX_RE.sub("", values[0])
        album = ""
        if prefer_last_fields:
            if len(values) >= 3:
                album, title, artist = values[-3:]
            elif len(values) == 2:
                title, artist = values
            else:
                title = artist = ""
        elif fields_are_numbered:
            if len(values) >= 3:
                artist, title, album = values[:3]
            elif len(values) == 2:
                artist, title = values
            else:
                title = artist = ""
        elif len(values) >= 2:
            title, artist = values[:2]
            if len(values) >= 3:
                album = values[2]
        else:
            title = artist = ""
        if len(values) < 2:
            raise ValueError(
                "Each scrobble needs a track title, artist, and timestamp."
            )

        utc_timestamp = int(timestamp.timestamp())
        local_time = timestamp.astimezone()
        track = {
            "artist": {"#text": artist},
            "name": title,
            "date": {
                "uts": str(utc_timestamp),
                "#text": (
                    f"{local_time.day:02d} "
                    f"{LASTFM_MONTH_ABBREVIATIONS[local_time.month - 1]} "
                    f"{local_time.year}, {local_time:%H:%M}"
                ),
            }
        }
        if album:
            track["album"] = {"#text": album}
        parsed_tracks.append(track)

    block = []

    def flush_block():
        nonlocal block
        if not block:
            return

        timestamp = None
        fields = []
        for value in block:
            parsed_time = parse_time_with_dedup(value)
            if parsed_time is not None:
                timestamp = parsed_time
            else:
                fields.append(value)
        if timestamp is not None:
            make_track(
                fields,
                timestamp,
                prefer_last_fields=plain_lastfm_text
            )
        block = []

    plain_lastfm_text = any(
        line.strip().casefold() in {
            "love this track", "buy", "more", "play track"
        }
        for line in text.splitlines()
    )

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        markdown_row = _parse_lastfm_markdown_row(line, now_local)
        if markdown_row is not None:
            flush_block()
            title, artist, album, timestamp = markdown_row
            track_fields = [title, artist]
            if album:
                track_fields = [album, title, artist]
            make_track(
                track_fields,
                timestamp,
                prefer_last_fields=bool(album)
            )
            continue
        row_fields = re.split(r"\t+|\s*\|\s*", line)
        if len(row_fields) > 1:
            row_times = [
                (index, parse_time_with_dedup(field))
                for index, field in enumerate(row_fields)
            ]
            timestamp_fields = [
                (index, timestamp)
                for index, timestamp in row_times
                if timestamp is not None
            ]
            if timestamp_fields:
                flush_block()
                time_index, timestamp = timestamp_fields[-1]
                make_track(
                    row_fields[:time_index] + row_fields[time_index + 1:],
                    timestamp,
                    fields_are_numbered=bool(NUMBERED_PREFIX_RE.match(line))
                )
                continue

        if _parse_scrobble_time(line, now_local) is not None:
            if any(
                _parse_scrobble_time(value, now_local) is not None
                for value in block
            ):
                flush_block()
            block.append(line)
            if len(block) > 1 and not any(
                _parse_scrobble_time(value, now_local) is not None
                for value in block[:-1]
            ):
                flush_block()
            continue


        block.append(line)

    flush_block()
    if not parsed_tracks:
        raise ValueError(
            "No scrobbles found. Include each track's title, artist, and "
            "a supported timestamp."
        )
    return parsed_tracks


def normalize_pasted_text(text, now=None, album_lookup=None):
    """Parse pasted Last.fm text and re-render it in a readable form.

    Each scrobble becomes ``N) Artist | Title | Album | <local time>`` sorted
    by time (newest first). Relative timestamps are resolved to absolute local
    times. The output can be pasted back into the manual input: the leading
    ``N)`` is ignored by the parser.

    ``album_lookup`` (optional) maps ``(artist_key, title_key)`` to an album
    name. It only fills in albums missing from the pasted text; an album
    already present is never replaced.
    """
    tracks = parse_custom_scrobbles(text, now=now)
    rows = []
    for track in tracks:
        artist = _text_field(track.get("artist"))
        album = _text_field(track.get("album"))
        title = track.get("name", "") or ""
        uts = int(track["date"]["uts"])
        if not album and album_lookup:
            album = album_lookup.get((normalize(artist), normalize(title)))
        rows.append((uts, title, artist, album))
    rows.sort(key=lambda row: row[0], reverse=True)
    lines = []
    for number, (uts, title, artist, album) in enumerate(rows, start=1):
        local_time = datetime.fromtimestamp(uts).astimezone().strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        fields = [artist, title]
        if album:
            fields.append(album)
        fields.append(local_time)
        lines.append(f"{number}) " + " | ".join(fields))
    return "\n".join(lines)


def _text_field(value):
    if isinstance(value, dict):
        return value.get("#text", "") or ""
    if isinstance(value, str):
        return value
    return ""


def normalize(text):

    if not text:
        return ""

    text = unicodedata.normalize("NFKD", str(text))

    text = text.lower()

    # apostrophe variants
    text = (
        text
        .replace("'", "")
        .replace("’", "")
        .replace("‘", "")
        .replace("`", "")
        .replace("´", "")
    )

    # quote variants
    text = (
        text
        .replace('"', "")
        .replace("“", "")
        .replace("”", "")
    )

    # normalize ampersands
    text = text.replace("&", " and ")

    # normalize separators
    text = (
        text
        .replace("/", " ")
        .replace("\\", " ")
        .replace("-", " ")
        .replace("_", " ")
        .replace(":", " ")
    )

    # keep only letters and digits
    text = _NON_WORD_RE.sub("", text)

    return text


def make_track_key(artist_name, track_title):
    """Album-agnostic track identity: artist + title only."""
    return "|".join([
        normalize(artist_name),
        normalize(track_title)
    ])

