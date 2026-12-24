# Council meeting announcements

Greg expands recurring events from the private Google Council Calendar and
checks for announcements every five minutes. A confirmed Council text,
voice, or opening meeting receives notices three days, one day, and one hour
before its start. Day-based notices use the same Eastern wall-clock time
across daylight saving; Discord renders the timestamps in each reader's time
zone. Calendar changes affect unsent reminders. Cancelled and non-meeting
events are not announced. No links, descriptions, or attendees from the
calendar are published. Announcements do not ping anyone, including in recess.

A 30-minute grace period handles brief interruptions. Stale reminders do not
replay in a burst. A SQLite delivery record in Greg's persistent data directory
prevents duplicate announcements after restart.

## Enable on the host

1. Enable the Google Calendar API for Greg's Google Cloud project.
2. Give Greg a dedicated Google identity with **See all event details** on
   the Council Calendar only. Do not make the calendar public. The code
   requests only the Calendar Events read-only scope.
3. Configure Application Default Credentials on the host. Prefer workload
   identity where supported; if a service-account credential file is required,
   store it as a protected host secret and set `GOOGLE_APPLICATION_CREDENTIALS`
   to its path. Never commit the credential JSON or put it in Discord.
4. Set `GREG_COUNCIL_CALENDAR_ID` to the private Council Calendar ID.
   The Discord destination defaults to <#1224828238426275891>;
   `GREG_COUNCIL_ANNOUNCEMENTS_CHANNEL_ID` can override it. The channel
   must be private and visible to the Council Members role. Greg needs Send Messages.
5. Install the updated dependencies and redeploy. Without a configured
   calendar ID the job stays off. Verify read access and the first scheduled
   announcement before relying on it.
