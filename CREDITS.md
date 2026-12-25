# Credits

Where the idea behind each prediction method comes from. All of them are
written for this project from a description, not from the original source.
Generated from the methods by `scripts/write_docs.py`.

## GPS delay (`gps`)

- [gtfs.zone](https://github.com/gtfs-zone/gtfs-zone-rt-delay-estimator), Max Katz-Christy and gtfs.zone contributors, AGPL-3.0-or-later: Schedule plus the current delay, held constant.

## Fading GPS delay (`gps-decay`)

- [gtfs.zone](https://github.com/gtfs-zone/gtfs-zone-rt-delay-estimator), Max Katz-Christy and gtfs.zone contributors, AGPL-3.0-or-later: The current delay relaxing towards the timetable.

## GPS delay with slack (`gps-slack`)

- [onebusaway-application-modules](https://github.com/camsys/onebusaway-application-modules), Brian Ferris, University of South Florida, Apache-2.0: A late vehicle recovers by using the slack in the schedule.

## Last stop delay (`last-stop`)

- [gtfs.zone](https://github.com/gtfs-zone/gtfs-zone-rt-delay-estimator), Max Katz-Christy and gtfs.zone contributors, AGPL-3.0-or-later: Schedule plus the delay at the last stop.

## Schedule (`schedule`)

- [gtfs.zone](https://github.com/gtfs-zone/gtfs-zone-rt-delay-estimator), Max Katz-Christy and gtfs.zone contributors, AGPL-3.0-or-later: The timetable as the reference to beat.
