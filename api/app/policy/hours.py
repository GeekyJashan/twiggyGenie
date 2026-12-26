"""Opening hours.

The dataset gives every restaurant an ``open_hours`` string such as
``"10:00-23:00"`` or ``"18:00-02:00"`` - the second wraps past midnight. This
module parses that and answers whether a restaurant is within its window at a
given moment, in **IST**, because the restaurants are in Indian cities and the
server is not.

## Why this is computed but not enforced by default

Measured across the 120 seeded restaurants, hour by hour in IST:

===========  ===========================
IST hour     restaurants orderable
===========  ===========================
10:00-17:00  99
18:00-22:00  111
23:00-01:00  12
**02:00-09:00**  **0**
===========  ===========================

108 of the 120 restaurants share the single window ``10:00-23:00``, so
enforcing the clock makes the entire service dead for eight hours a night. An
automated test run at 04:00 IST would find *nothing orderable anywhere* and
every request would fail with ``restaurant_closed``.

That is a property of this fixture data, not of the rule. A real catalogue has
24-hour places. So:

* ``open_now`` is computed and returned on every restaurant, so clients can
  show it and an agent can mention it, and
* **ordering is gated on the ``is_open`` column**, which is what the dataset
  README specifies ("Restaurants with ``is_open: false`` must not take
  orders") and what the nine permanently-closed rows exist to test.

Set ``ENFORCE_OPEN_HOURS=true`` to also gate on the clock. The logic is tested
either way; the flag only decides whether a closed window refuses an order or
merely reports itself.
"""

from __future__ import annotations

import re
from datetime import datetime, time, timedelta, timezone

#: Restaurants are in Indian cities; the server is not necessarily.
IST = timezone(timedelta(hours=5, minutes=30))

_HOURS = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$")


def parse_hours(value: str | None) -> tuple[time, time] | None:
    """``"18:00-02:00"`` -> ``(time(18, 0), time(2, 0))``.

    Returns ``None`` for anything unparseable, which callers treat as "no
    stated hours" rather than "closed" - a malformed string in the catalogue
    must not silently make a restaurant unorderable.
    """
    if not value:
        return None
    match = _HOURS.match(value)
    if not match:
        return None
    sh, sm, eh, em = (int(g) for g in match.groups())
    # "24:00" is a legitimate way to write midnight.
    if sh == 24:
        sh = 0
    if eh == 24:
        eh = 0
    if not (0 <= sh <= 23 and 0 <= eh <= 23 and 0 <= sm <= 59 and 0 <= em <= 59):
        return None
    return time(sh, sm), time(eh, em)


def now_ist() -> datetime:
    return datetime.now(IST)


def is_within_hours(open_hours: str | None, at: datetime | None = None) -> bool:
    """Whether the stated window contains ``at`` (default: now, IST).

    A window whose end is not after its start wraps past midnight, so
    ``18:00-02:00`` covers 23:00 and 01:00 but not 03:00. Unparseable or
    missing hours count as always open.
    """
    parsed = parse_hours(open_hours)
    if parsed is None:
        return True

    start, end = parsed
    moment = (at or now_ist()).astimezone(IST).time()

    if start == end:
        # Degenerate window, e.g. "00:00-00:00". Read as always open.
        return True
    if start < end:
        return start <= moment < end
    # Wraps midnight.
    return moment >= start or moment < end


def describe_hours(
    open_hours: str | None,
    at: datetime | None = None,
    *,
    orderable: bool | None = None,
) -> str:
    """A short phrase an agent can say, e.g. "closed now, opens 10:00".

    ``orderable`` is whether the server will actually accept an order right
    now. When the clock and the server disagree - which is the normal state
    between 02:00 and 10:00 IST while ENFORCE_OPEN_HOURS is off - the phrase
    says so outright. Reporting "closed now" and then taking the order is the
    kind of quiet contradiction that reads as a bug, and anyone checking the
    payload against the behaviour deserves the real answer.
    """
    parsed = parse_hours(open_hours)
    if parsed is None:
        return "open"
    start, end = parsed
    within = is_within_hours(open_hours, at)
    if within:
        return f"open until {end:%H:%M}"
    if orderable:
        return f"outside stated hours ({open_hours}), still accepting orders"
    return f"closed now, opens {start:%H:%M}"
