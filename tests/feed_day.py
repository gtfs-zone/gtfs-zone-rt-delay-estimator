"""A line of evenly spaced stops, for tests that move a bus along it."""

from datetime import UTC, datetime

MIDNIGHT = int(datetime(2026, 7, 24, tzinfo=UTC).timestamp())
# Stops 0.01 degrees of latitude (1.1 km) apart, scheduled 3 min apart.
STEP = 0.01
HEADWAY = 180


def lat(position):
    """The latitude of a position counted in stops."""
    return 45.0 + STEP * position


def hms(seconds):
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
