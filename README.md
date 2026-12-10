# ymca_pool
YMCA pool schedule retriever

This script pulls the YMCA lap pool schedule for the current week, for the Orokawa Branch at the Y in Maryland.  It writes the content
as a JSON file.  The index.html page is a simple website to display the schedule as a weekly calendar of pool events, with lap lane info.

Run `python ymca_fetch.py` to get the schedule and write to a `lap_pool_week.json` file.  Use `--week-offset 1` to fetch next week.

Run `python -m http.server [port]` to start a local webserver, which loads the `index.html` page (a single-page Vue app with week and day views,
a live "lap lanes right now" summary, and a lane-by-lane layout).

### Where the data comes from

- **Live (GroupExPro feed)**: Lap Swim and Water Walking with lane counts, water fitness classes, Family Swim, and pool open hours.
- **Inferred**: Swim Team, Swim Lessons and Masters Swim are not published in the feed.  Any lanes the feed leaves unassigned during open
  hours are treated as reserved, so lane counts stay correct even when the Y changes its schedule.
- **Labels ([pool_programs.json](pool_programs.json))**: names for that reserved space, taken from the posted pool schedule.  These are only
  labels and lane hints; leftover space is shown as "Reserved".  When a new schedule is posted, update the times and the `effective` dates.
  `ymca_fetch.py` and the web page warn when the current week falls outside those dates.

Run `python ymca_status.py` to generate a new `status.json` file.  This file contains current pool event info extracted into a single json, for publishing to Home Assistant.

Run `python ymca_publish.py --status` to publish to new status to your Home Assistant using [MQTT](https://www.home-assistant.io/integrations/mqtt). Run this periodically.

Run `python ymca_publish.py --device` to publish the [Device Discovery](https://www.home-assistant.io/integrations/mqtt/#device-discovery-payload) info to Home Assistant.  Run this once one first setup.


**Note**: this entire codebase was vibe coded with gpt-5.3-codex.
