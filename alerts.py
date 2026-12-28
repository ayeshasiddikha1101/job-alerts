"""Research assistant jobs in Germany, on the phone (ntfy). Reads public job lists and sends only the new ones.

    python alerts.py check       read every list that is due, send the new jobs
    python alerts.py preview     show what would be kept right now; sends and saves nothing
    python alerts.py test        send one test alert

The topic is a secret: environment variable NTFY_TOPIC or the untracked file topic.txt. Only Python itself is needed (3.11+).
"""
import html
import json
import os
import re
import sys
import time
import tomllib
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote_plus, urlparse

HERE = Path(__file__).parent
AGENT = {"User-Agent": "job-alerts/1.0 (personal job alerts)"}


# ---------------------------------------------------------------- small helpers
def fetch(url, data=None):
    head = dict(AGENT, **({"Content-Type": "application/json"} if data is not None else {}))
    body = json.dumps(data).encode() if data is not None else None
    with urllib.request.urlopen(urllib.request.Request(url, body, head), timeout=40) as r:
        return r.read()


def text_of(markup):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(str(markup or ""))))).strip()


def fold(s):
    s = str(s or "").lower().replace("ß", "ss")
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def job(source, title, employer, place, url, desc="", market=""):
    """market: the country whose list it stands in ("de", "fr", ...)."""
    return {"source": source, "title": text_of(title), "employer": text_of(employer), "place": text_of(place), "url": url,
            "desc": text_of(desc), "market": market}


# ---------------------------------------------------------------- the lists
def jobwatcher(o):
    d = json.loads(fetch(o["url"]))
    return [job("jobwatcher", j["title"], j["employer"], j["place"], j["url"], market="de")
            for j in d["jobs"]]


MARKETS = {"com": "de", "de": "de", "at": "at", "ch": "ch", "fr": "fr", "nl": "nl", "uk": "gb"}


def arbeitnow(o):
    out = []
    for page in range(1, o.get("pages", 3) + 1):
        for j in json.loads(fetch(f"https://www.arbeitnow.com/api/job-board-api?page={page}"))["data"]:
            end = urlparse(j["url"]).netloc.rsplit(".", 1)[-1]
            out.append(job("Arbeitnow", j["title"], j["company_name"], j["location"], j["url"], j["description"], MARKETS.get(end, end)))
    return out


STATES = dict(zip("123456789ABCDEFG", ("Baden-Württemberg", "Bavaria", "Berlin", "Brandenburg", "Bremen", "Hamburg", "Hesse", "Mecklenburg-Vorpommern", "Lower Saxony",
                                       "North Rhine-Westphalia", "Rhineland-Palatinate", "Saarland", "Saxony", "Saxony-Anhalt", "Schleswig-Holstein", "Thuringia")))


def eures(o):
    """The EU's own portal, which carries the jobs of the German employment agency. Its robots.txt asks for 10 seconds between two requests."""
    out, refused = {}, 0
    for n, word in enumerate(o["words"]):
        if n:
            time.sleep(10)
        try:
            d = json.loads(fetch("https://europa.eu/eures/api/jv-searchengine/public/jv-search/search", {
                "resultsPerPage": 50, "page": 1, "sortSearch": "MOST_RECENT", "keywords": [{"keyword": word, "specificSearchCode": "TITLE"}],
                "publicationPeriod": "LAST_WEEK", "locationCodes": ["de"], "occupationUris": [], "skillUris": [], "requiredExperienceCodes": [],
                "positionScheduleCodes": [], "sectorCodes": [], "educationAndQualificationLevelCodes": [], "positionOfferingCodes": [],
                "euresFlagCodes": [], "otherBenefitsCodes": [], "requiredLanguages": [], "minNumberPost": None, "sessionId": "job-alerts"}))
        except urllib.error.HTTPError as e:
            if e.code != 400:
                raise
            refused += 1                             # a word without any hit is answered with 400
            if refused == len(o["words"]):
                raise
            continue
        for j in d["jvs"]:
            out[j["id"]] = job("EURES", re.sub(r"\s*\((?:[^()]|\([^()]*\))*\)\s*$", "", j["title"]),      # the agency adds the occupation in brackets
                                (j.get("employer") or {}).get("name"),
                               ", ".join(dict.fromkeys(STATES[c[2]] for c in (j.get("locationMap") or {}).get("DE") or [] if c and c[2:3] in STATES)) or "Germany",
                               f"https://europa.eu/eures/portal/jv-se/jv-details/{j['id']}?lang=en",
                               j.get("description"), "de")
    return list(out.values())


def hochschuljob(o):
    """hochschul-job.de: jobs at universities and research institutes, the 10 newest for each word."""
    out = {}
    for word in o["words"]:
        for i in ET.fromstring(fetch(f"https://www.hochschul-job.de/?feed=job_feed&search_keywords={quote_plus(word)}")).iter("item"):
            tail = {e.tag.rsplit("}", 1)[-1]: e.text or "" for e in i}
            out[tail["link"]] = job("hochschul-job.de", tail["title"], tail.get("company", ""), tail.get("location", ""), tail["link"], tail.get("encoded") or tail.get("description"), market="de")
        time.sleep(1)
    return list(out.values())


SOURCES = {f.__name__: f for f in (jobwatcher, arbeitnow, eures, hochschuljob)}


# ---------------------------------------------------------------- which jobs are wanted
# What a research assistant job is called. These words are enough, whoever the employer is:
CLEAR = re.compile(r"\bhiwis?\b|\bhilfswissenschaft\w*|wissenschaftlich\w*([^a-z]+\w{1,3})?[^a-z]+(und |oder )?(studentisch\w*[^a-z]+)?(hilfskr\w*|assisten\w*)|(research|scientific|graduate) assistant|"
                   r"assistant researcher|\b[sw]hk\b|\bwhb\b|forschungsassisten\w*|forschungsstudent\w*")
# These are also used by companies and offices, so the employer or the ad has to be about research:
OPEN = re.compile(r"studentisch\w*([^a-z]+\w{1,3})?[^a-z]+(hilfskr\w*|beschaftigung|beschaftigte\w*|mitarbeit\w*|assisten\w*)|student (assistant|worker|employee)|student or research assistant|teaching assistant")
RESEARCH = re.compile(r"universit|hochschul|fakultat|faculty|institut|fraunhofer|max[- ]planck|leibniz|helmholtz|\bdlr\b|luft- und raumfahrt|rwth|\btum?\b|\bkit\b|\bfu\b|\bhu\b|\blmu\b|\bfau\b|\bhft\b|"
                      r"\bdfki\b|\bdkfz\b|\bdzne\b|\bcispa\b|\bgesis\b|\bdesy\b|charite|uniklinik|universitatsklinik|wissenschaft|forschung|research|science|professur|lehrstuhl|college|campus|\blab(or|oratory)?\b")
# A finished master's degree is asked for: "Wissenschaftliche:r Mitarbeiter:in", "Research Associate", postdoc.
GRADUATE = re.compile(r"wissenschaftlich\w*([^a-z]+\w{1,3})?[^a-z]+mitarbeit\w*|research associate|postdoc\w*|doktorand\w*|doctoral|\bphd\b|promotion|\be ?g? ?13\b")
PAID_13 = re.compile(r"\b(e|eg|entgeltgruppe|tv-?l|tv-?h|tvod|pay (grade|group|scale))[ -]*(e ?)?13\b|\b13 tv")    # the pay of people with a master's degree


ABROAD = re.compile(r"\b(austria|osterreich|vienna|wien|graz|linz(?! am)|salzburg|switzerland|schweiz|suisse|zurich|geneva|geneve|basel|bern|lausanne|netherlands|nederland|amsterdam|"
                    r"rotterdam|eindhoven|utrecht|belgium|brussels|france|paris|lyon|spain|madrid|barcelona|portugal|lisbon|lisboa|italy|milan|milano|rome|poland|warsaw|krakow|czechia|"
                    r"prague|denmark|copenhagen|sweden|stockholm|norway|oslo|finland|helsinki|ireland|dublin|united kingdom|uk|london|england|scotland|hungary|budapest|romania|bucharest|"
                    r"greece|athens|bulgaria|sofia|usa|united states|new york|canada|toronto|india|bangalore|singapore|australia|luxembourg|estonia|tallinn|latvia|lithuania|croatia|slovenia|slovakia|luzern|lucerne|berner|liechtenstein|winterthur|st\.? ?gallen|fribourg|israel|tel aviv|turkey|istanbul|dubai|brazil|mexico|japan|tokyo|china|abroad)\b")
HOME = re.compile(r"\b(germany|deutschland|deu|berlin|munich|munchen|hamburg|cologne|koln|frankfurt|stuttgart|dusseldorf|leipzig|dresden|hannover|nuremberg|nurnberg|bremen|essen|dortmund|bonn|karlsruhe)\b|, de\b")
def in_germany(j):
    place = fold(j["place"])
    if HOME.search(place):
        return True
    return j["market"] == "de" and not ABROAD.search(place + " " + fold(j["employer"]))


def wanted(j, settings):
    """The label of the alert, or "" for a job that isn't wanted."""
    title = fold(j["title"])
    if not in_germany(j) or any(re.search(rf"\b{re.escape(fold(w))}\b", title) for w in settings.get("skip_words", [])):
        return ""
    student = re.search(r"studentisch|student (assistant|research)|student or|hilfskr|hilfswiss|hiwi|\b[sw]hk\b", title)
    if GRADUATE.search(title) and not student or not student and PAID_13.search(fold(j["desc"])):
        return "Research associate" if settings.get("graduates") else ""
    if CLEAR.search(title):
        return "Research assistant"
    if OPEN.search(title) and (not j["employer"] or RESEARCH.search(fold(j["employer"])) or RESEARCH.search(title)):
        return "Research assistant"
    return ""


def key(j):
    """The same job in two lists, or with other gender tags, is one job."""
    t = fold(j["title"])
    first = re.split(r"[ ,/]", fold(j["place"]))[0]
    if len(first) > 2 and t.startswith(first + " "):         # "Zittau Studentische Hilfskraft ..." elsewhere stands without the town
        t = t[len(first):]
    t = re.sub(r"\((mwd|gn|fmx|m,w,d)\)|\([^)]*\b[mwdfx]\b[^)]*\)|\b[mwfdxh]\s?[/|]\s?[mwfdxh](\s?[/|]\s?[mwfdxh])?\b|:?\*?in(nen)?\b(?=[^a-z]|$)", " ", t)
    e = re.sub(r"\b(gmbh|ag|se|co|kg|kgaa|inc|ltd|llc|bv|sa|group|e ?v)\b", " ", fold(j["employer"]))
    e = "fraunhofer" if "fraunhofer" in e else e
    return re.sub(r"[^a-z0-9]+", "", e)[:40] + "|" + re.sub(r"[^a-z0-9]+", "", t)[:90]


# ---------------------------------------------------------------- the phone
def topic():
    f = HERE / "topic.txt"
    return (os.environ.get("NTFY_TOPIC") or (f.read_text(encoding="utf-8") if f.exists() else "")).strip()


def send(message):
    t = topic()
    if not t:
        sys.exit("No ntfy topic: set NTFY_TOPIC or write it into topic.txt.")
    fetch("https://ntfy.sh/", {"topic": t, **message})


def single(j):
    """A job, written the way jobwatcher writes its alerts, so the page "Jobs & applications" of the Apply Assistant can read it:
    "🔬 HiWi · employer", then the job's title, the place and the site it was found on. Notices keep a form that page skips."""
    if not j["label"].startswith("Research") or not j["employer"]:
        return {"title": f"{j['label']}: {j['title']}"[:200], "message": " · ".join(x for x in (j["employer"], j["place"], j["source"]) if x)[:500],
                "click": j["url"], "tags": ["microscope" if j["label"].startswith("Research") else "bell"]}
    kind = "HiWi" if j["label"] == "Research assistant" else j["label"]
    lines = [j["title"][:300], f"📍 {j['place']}" if j["place"] else "", "" if j["source"] == "jobwatcher" else f"via {j['source']}"]
    return {"title": f"🔬 {kind} · {j['employer']}"[:200], "message": "\n".join(x for x in lines if x)[:900], "click": j["url"]}


def bundle(js):
    lines = [f"{j['label']}: {j['title'][:90]} · {j['employer'][:40]}\n{j['url']}" for j in js]
    return {"title": f"{len(js)} more new jobs", "message": "\n\n".join(lines), "tags": ["briefcase"]}


def deliver(state, settings, now, post=send):
    """One alert per job, up to a number per run and day; the rest in lists, because ntfy takes 250 messages a day
    for free. What can't be sent stays in the queue for the next run."""
    day = now.date().isoformat()
    if state.get("day") != day:
        state.update(day=day, sent=0)
    singles, q = settings["singles_per_run"], state["queue"]
    while q and state["sent"] < settings["messages_per_day"]:
        if singles > 0 and state["sent"] < settings["singles_per_day"]:
            n, m, singles = 1, single(q[0]), singles - 1
        else:
            n = 0
            while n < min(len(q), 12) and len(bundle(q[:n + 1])["message"].encode()) < 3800:
                n += 1
            n = max(n, 1)
            m = bundle(q[:n]) if n > 1 else single(q[0])
        try:
            post(m)
        except (urllib.error.URLError, OSError) as e:
            print("ntfy refused, the rest is sent next time:", e)
            return
        state["sent"] += 1
        del q[:n]


# ---------------------------------------------------------------- one run
def read_all(settings, due):
    def one(name):
        try:
            return name, SOURCES[name](settings["source"][name]), None
        except Exception as e:                       # one broken list must not stop the others
            return name, [], f"{type(e).__name__}: {e}"[:200]
    with ThreadPoolExecutor(4) as pool:
        return list(pool.map(one, due))


def check(settings, state, now, reader=read_all, post=send):
    stamp = now.timestamp()
    state.setdefault("seen", {}), state.setdefault("queue", []), state.setdefault("read", {}), state.setdefault("failed", {})
    on = {n: s for n, s in settings["source"].items() if s.get("on", True)}
    # Three minutes early is fine: GitHub's clock is never exact.
    due = [n for n, s in on.items() if stamp - state["read"].get(n, 0) >= s["minutes"] * 60 - 180]
    today, started = now.date().isoformat(), bool(state["seen"])
    for name, jobs, error in reader(settings, due):
        if error or not jobs:
            state["failed"][name] = state["failed"].get(name, 0) + 1
            print(f"{name}: NOT READ ({error or 'empty list'}), {state['failed'][name]} times in a row")
            if state["failed"][name] == 24:
                state["queue"].append({"label": "Notice", "title": f"{name} can't be read any more", "employer": error or "empty list", "place": "", "url": "https://ntfy.sh", "source": "job alerts"})
            continue
        first = name not in state["read"]            # a list read for the first time is learnt silently
        state["failed"].pop(name, None)
        state["read"][name] = stamp
        kept = new = 0
        for j in jobs:
            label = wanted(j, settings)
            if not label:
                continue
            kept += 1
            k = key(j)
            if k not in state["seen"] and not first:
                new += 1
                state["queue"].append({"label": label, **{x: j[x] for x in ("title", "employer", "place", "url", "source")}})
            state["seen"][k] = today
        print(f"{name}: {len(jobs)} jobs, {kept} wanted, {new} new" + (" (first time: saved without alerts)" if first else ""))
    if not started and state["seen"]:
        state["queue"].insert(0, {"label": "Job alerts", "title": "it works", "employer": f"{len(state['seen'])} open jobs are known now", "place": "from here on you get every new one", "url": "https://ntfy.sh", "source": "job alerts"})
    old = now.timestamp() - 120 * 86400
    state["seen"] = {k: d for k, d in state["seen"].items() if datetime.fromisoformat(d).replace(tzinfo=timezone.utc).timestamp() > old}
    waiting = len(state["queue"])
    deliver(state, settings, now, post)
    print(f"{waiting - len(state['queue'])} jobs sent, {len(state['queue'])} waiting, {state.get('sent', 0)} messages today")
    return due


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    what = argv[0] if argv else ""
    settings = tomllib.loads((HERE / "settings.toml").read_text(encoding="utf-8"))
    if what == "test":
        send({"title": "Test: job alerts", "message": "This is what an alert looks like.", "tags": ["white_check_mark"], "click": "https://ntfy.sh"})
        print("Sent.")
    elif what == "preview":
        on = [n for n, s in settings["source"].items() if s.get("on", True)]
        for name, jobs, error in read_all(settings, on):
            keep = [(wanted(j, settings), j) for j in jobs]
            keep = [(w, j) for w, j in keep if w]
            print(f"\n== {name}: {error or f'{len(jobs)} jobs, {len(keep)} wanted'}")
            for w, j in keep[:int(argv[1]) if len(argv) > 1 else 10]:
                print(f"  {w}: {j['title'][:75]} | {j['employer'][:28]} | {j['place'][:30]}")
    elif what == "check":
        f = Path(os.environ.get("STATE_FILE") or HERE / "state.json")
        state = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        due = check(settings, state, datetime.now(timezone.utc))
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=0), encoding="utf-8")
        tmp.replace(f)
        if due and all(n in state["failed"] for n in due):
            sys.exit("No list could be read.")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
