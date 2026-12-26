# Research assistant jobs in Germany, on the phone

New student research jobs (HiWi, studentische / wissenschaftliche Hilfskraft, student research assistant) in every field, through the free
[ntfy](https://ntfy.sh) app. Jobs that ask for a finished master's degree are left out (`graduates` in `settings.toml`).

`settings.toml` holds the lists that are read, how often, and words you never want to see. `alerts.py` holds the rules.
The lists: jobwatcher (public project by Aditya74747: Fraunhofer, universities, institutes), hochschul-job.de, EURES (with the German employment
agency's jobs), Arbeitnow. Sites whose robots.txt or answer says no are not read.

    python alerts.py preview    what would be kept now; sends nothing
    python alerts.py test       one test alert
    python alerts.py check      one real run
    python tests/test_alerts.py

The first run only learns the open jobs; alerts start with the next new one.

## On GitHub

1. Public repository (runs this often are free only there), push this folder.
2. Settings, Secrets and variables, Actions: new secret `NTFY_TOPIC` with the topic. Never write the topic into a file that is pushed:
   whoever knows it can read the alerts.
3. Actions, "job alerts", Run workflow. To pause: Disable workflow.
