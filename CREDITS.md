# Credits

Where the idea behind each prediction method comes from. All of them are
written for this project from a description, not from the original source.
Generated from the methods by `scripts/write_docs.py`.

## Usual times and vehicle in front (`blend`)

- [TheTransitClock](https://github.com/TheTransitClock/transitime), Michael Smith, Sean Og Crudden, Simon Berrebi and others, GPL-3.0-or-later: A Kalman filter per segment over the last vehicle's time and the historical mean and variance.

## Usual delay change (`delay-drift`)

- [Transitmap](https://github.com/fabianzeiher/transitmap), Fabian Zeiher, Jonathan Arns, MIT: The last delay plus the median delay change of each remaining segment.

## GPS delay (`gps`)

- [gtfs.zone](https://github.com/gtfs-zone/gtfs-zone-rt-delay-estimator), Max Katz-Christy and gtfs.zone contributors, AGPL-3.0-or-later: Schedule plus the current delay, held constant.

## Fading GPS delay (`gps-decay`)

- [gtfs.zone](https://github.com/gtfs-zone/gtfs-zone-rt-delay-estimator), Max Katz-Christy and gtfs.zone contributors, AGPL-3.0-or-later: The current delay relaxing towards the timetable.

## GPS delay with slack (`gps-slack`)

- [onebusaway-application-modules](https://github.com/camsys/onebusaway-application-modules), Brian Ferris, University of South Florida, Apache-2.0: A late vehicle recovers by using the slack in the schedule.

## Last stop delay (`last-stop`)

- [gtfs.zone](https://github.com/gtfs-zone/gtfs-zone-rt-delay-estimator), Max Katz-Christy and gtfs.zone contributors, AGPL-3.0-or-later: Schedule plus the delay at the last stop.

## Vehicle in front (`last-vehicle`)

- [TheTransitClock](https://github.com/TheTransitClock/transitime), Michael Smith, Sean Og Crudden, Simon Berrebi and others, GPL-3.0-or-later: The travel time of the last vehicle over the same segment.
- [bustime](https://github.com/bustime-org/bustime), Bustime ULDA, MIT: Travel times taken from the vehicle in front.

## Schedule (`schedule`)

- [gtfs.zone](https://github.com/gtfs-zone/gtfs-zone-rt-delay-estimator), Max Katz-Christy and gtfs.zone contributors, AGPL-3.0-or-later: The timetable as the reference to beat.

## Usual travel times (`segment-history`)

- [TheTransitClock](https://github.com/TheTransitClock/transitime), Michael Smith, Sean Og Crudden, Simon Berrebi and others, GPL-3.0-or-later: Mean travel time per segment and time of day, after dropping outliers by their ratio to the mean.
- [bus_arrival_prediction](https://github.com/JoshuaW1990/bus_arrival_prediction), Jun Wang, MIT: Historical average travel time per segment.

## Live segment speeds (`segment-kalman`)

- [TransitNetworkModel](https://github.com/tmelliott/TransitNetworkModel), Tom Elliott, None found: ideas only: A Kalman filter over the speed on each segment of the network.
- [phd-thesis](https://github.com/tmelliott/phd-thesis), Tom Elliott, None found: ideas only: How the filter's variance grows, and the starting values of its parameters.
