# Job alerts

New jobs on the phone, through the free [ntfy](https://ntfy.sh) app.

- **Germany:** internships, theses, working-student and part-time jobs in every field.
- **Abroad:** only fully remote jobs that can be done from Germany, in English, in every field.

`settings.toml` holds the lists that are read, how often, and words you never want to see. `alerts.py` holds the rules.

| List | What it brings |
|---|---|
| jobwatcher (public project by Aditya74747) | company career pages, student and remote jobs |
| Arbeitnow, EURES | all employers in Germany (EURES carries the employment agency's jobs) |
| Himalayas, Jobicy, Remote OK, Working Nomads, We Work Remotely | remote jobs |
| 14 investor pages, Berlin Startup Jobs, Y Combinator, Hacker News | start-ups |

Every alert opens the job where it was found and names that list. Sites whose robots.txt or answer says no are not read.

## Use

    python alerts.py preview    what would be kept now; sends nothing
    python alerts.py test       one test alert
    python alerts.py check      one real run
    python tests/test_alerts.py

The first run only learns the open jobs; alerts start with the next new one. ntfy allows 250 messages a day for free: the first jobs of
a run come one by one, the rest in lists, and nothing is dropped.

## On GitHub

1. Public repository (runs this often are free only there), push this folder.
2. Settings, Secrets and variables, Actions: new secret `NTFY_TOPIC` with the topic. Never write the topic into a file that is pushed:
   whoever knows it can read the alerts.
3. Actions, "job alerts", Run workflow. To pause: Disable workflow.
