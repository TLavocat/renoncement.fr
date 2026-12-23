"""Annual lottery draw (Règlement §3).

Log-safe by construction: email addresses are NEVER printed — the winner is
announced as a sheet row number (open the spreadsheet at that row to read the
address) plus a truncated hash. This makes the script safe to run either
locally or from the manual "Lottery draw" GitHub Action, even though Actions
logs of a public repo are world-readable.

    python scripts/draw.py --dry-run   # ticket table only, no draw
    python scripts/draw.py             # the real draw
    python scripts/draw.py --since 2026-12-23   # override the season start

Only REX submitted on or after the current season start count. The start is
read from hugo.toml (the last params.seasons entry) — the same date the home
page odds use, so the draw pool matches what the site advertised. Use --since
for a redraw after hugo.toml has already been bumped to the next season.

Each participant's published REX count is converted to tickets with a
diminishing-returns formula: entry n is worth 2 ** (1 - ceil(n / 3)) tickets
(1, 1, 1, 1/2, 1/2, 1/2, 1/4, ...), an asymptotic cap of 6 tickets per email.
Quarantined REX do not count (Règlement §2, rétorsion).
"""

from __future__ import annotations

import hashlib
import math
import random
import sys
import tomllib
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from sync import (
    REX_WORKSHEET,
    compute_rex_id,
    fetch_quarantined_ids,
    TZ,
    fetch_rex_rows,
    get_spreadsheet,
    parse_row,
    parse_timestamp,
)

# The form uses Google's verified email collection ("Adresse e-mail" column).
# The first entry future-proofs a switch to an explicit optional question:
# rows are read in this order, first non-empty value wins.
EMAIL_HEADERS = [
    "Adresse e-mail (tirage au sort, facultatif)",
    "Adresse e-mail",
]
FIRST_DATA_ROW = 2  # sheet row 1 is the header
HUGO_CONFIG = Path(__file__).resolve().parent.parent / "hugo.toml"


def season_start(day: str) -> datetime:
    """Midnight Europe/Paris of a YYYY-MM-DD day, as the home page computes it."""
    return datetime.combine(date.fromisoformat(day), datetime.min.time(), tzinfo=TZ)


def configured_season_start() -> str:
    with HUGO_CONFIG.open("rb") as f:
        return tomllib.load(f)["params"]["seasons"][-1]["start"]


def ticket_value(n: int) -> float:
    """Ticket value of a participant's n-th published REX (1-indexed)."""
    return 2.0 ** (1 - math.ceil(n / 3))


def tickets_for(count: int) -> float:
    return sum(ticket_value(n) for n in range(1, count + 1))


@dataclass
class Participant:
    email_hash: str  # sha256 hex, truncated — safe to print
    first_row: int   # sheet row number of the participant's first REX
    count: int = 0


def eligible_participants(
    raw_rows: list[dict], quarantined: set[str], since: datetime | None = None
) -> dict[str, Participant]:
    """Group published REX rows by email. Keys are emails (never printed);
    Participant carries only log-safe fields. REX submitted before `since`
    belong to a previous season and are ignored."""
    participants: dict[str, Participant] = {}
    for index, raw in enumerate(raw_rows):
        entry = parse_row(raw)
        if entry is None:
            continue
        if compute_rex_id(entry.timestamp_raw) in quarantined:
            continue
        if since is not None and parse_timestamp(entry.timestamp_raw) < since:
            continue
        email = next(
            (value for header in EMAIL_HEADERS if (value := raw.get(header, "").strip().lower())),
            "",
        )
        if not email:
            continue
        if email not in participants:
            participants[email] = Participant(
                email_hash=hashlib.sha256(email.encode()).hexdigest()[:8],
                first_row=FIRST_DATA_ROW + index,
            )
        participants[email].count += 1
    return participants


def main() -> None:
    dry_run = "--dry-run" in sys.argv
    since_arg = sys.argv[sys.argv.index("--since") + 1] if "--since" in sys.argv else None
    since = season_start(since_arg or configured_season_start())
    print(f"Season start: REX submitted on/after {since:%d/%m/%Y %H:%M %Z}"
          f" ({'--since' if since_arg else 'hugo.toml'})")

    sheet = get_spreadsheet()
    raw_rows = fetch_rex_rows(sheet)
    quarantined = fetch_quarantined_ids(sheet)
    participants = eligible_participants(raw_rows, quarantined, since)

    if not participants:
        print("No eligible participants (no published REX with an email this season).")
        sys.exit(0)

    emails = sorted(participants)
    weights = [tickets_for(participants[email].count) for email in emails]

    print(f"{'participant (sha256:8)':>24} {'rex':>4} {'tickets':>8}")
    for email, weight in zip(emails, weights):
        participant = participants[email]
        print(f"{participant.email_hash:>24} {participant.count:>4} {weight:>8.3f}")
    print(f"total participants={len(emails)} total tickets={sum(weights):.3f}")

    if dry_run:
        print("Dry run: no draw performed.")
        return

    winner = participants[random.choices(emails, weights=weights, k=1)[0]]
    print(
        f"\nWinner: participant {winner.email_hash} — "
        f"open the spreadsheet, worksheet '{REX_WORKSHEET}', ROW {winner.first_row} "
        f"(their first REX) and read the email address there."
    )
    print("Reminder: ask for the winner's current-year FFVL (or equivalent) license,")
    print("and purge the email column one month after the draw (Règlement §3).")


if __name__ == "__main__":
    main()
