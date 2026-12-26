"""Job alerts on the phone (ntfy). Reads public job lists, keeps the wanted jobs and sends only the new ones.

    python alerts.py check       read every list that is due, send the new jobs
    python alerts.py preview     show what would be kept right now; sends and saves nothing
    python alerts.py test        send one test alert

The topic is a secret: environment variable NTFY_TOPIC or the untracked file topic.txt. Only Python itself is needed (3.11+).
"""
import base64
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
from urllib.parse import urlparse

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


def job(source, title, employer, place, url, desc="", types=(), market="", remote=False, open_to=None):
    """market: the country whose list it stands in ("de", "fr", ...). open_to: where a remote worker may live
    (list of names), None if the list doesn't say."""
    return {"source": source, "title": text_of(title), "employer": text_of(employer), "place": text_of(place), "url": url,
            "desc": text_of(desc), "types": [fold(t) for t in types], "market": market, "remote": bool(remote), "open_to": open_to}


# ---------------------------------------------------------------- the lists
def jobwatcher_student(o):
    d = json.loads(fetch(o["url"]))
    return [job("jobwatcher", j["title"], j["employer"], j["place"], j["url"], types=[j.get("kind") or "internship"], market="de", remote=j.get("remote"))
            for j in d["jobs"]]


def jobwatcher_remote(o):
    d = json.loads(fetch(o["url"]))
    return [job("jobwatcher", j["title"], j["employer"], j["place"], j["url"], types=[j.get("kind") or ""], remote=j.get("remote"),
                open_to=(["Germany"] if j.get("from_germany") else []) + list(j.get("live") or [])) for j in d["jobs"]]


MARKETS = {"com": "de", "de": "de", "at": "at", "ch": "ch", "fr": "fr", "nl": "nl", "uk": "gb"}


def arbeitnow(o):
    out = []
    for page in range(1, o.get("pages", 3) + 1):
        for j in json.loads(fetch(f"https://www.arbeitnow.com/api/job-board-api?page={page}"))["data"]:
            end = urlparse(j["url"]).netloc.rsplit(".", 1)[-1]
            out.append(job("Arbeitnow", j["title"], j["company_name"], j["location"], j["url"], j["description"], j["job_types"], MARKETS.get(end, end), j["remote"]))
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
            out[j["id"]] = job("EURES", j["title"], (j.get("employer") or {}).get("name"),
                               ", ".join(dict.fromkeys(STATES[c[2]] for c in (j.get("locationMap") or {}).get("DE") or [] if c and c[2:3] in STATES)) or "Germany",
                               f"https://europa.eu/eures/portal/jv-se/jv-details/{j['id']}?lang=en",
                               j.get("description"), j.get("positionScheduleCodes") or [], "de")
    return list(out.values())


def himalayas(o):
    """Remote jobs open to people in Germany, newest first."""
    out = []
    for page in range(1, o.get("pages", 3) + 1):
        for j in json.loads(fetch(f"https://himalayas.app/jobs/api/search?country=DE&sort=recent&page={page}"))["jobs"]:
            out.append(job("Himalayas", j["title"], j["companyName"], "Remote", j.get("guid") or j["applicationLink"], j["description"], [j.get("employmentType") or ""],
                           remote=True, open_to=j.get("locationRestrictions") or ["Worldwide"]))
        time.sleep(1)
    return out


def jobicy(o):
    return [job("Jobicy", j["jobTitle"], j["companyName"], "Remote", j["url"], j.get("jobDescription"), j.get("jobType") or [], remote=True, open_to=re.split(r",\s*", j.get("jobGeo") or ""))
            for j in json.loads(fetch("https://jobicy.com/api/jobs?count=100"))["jobs"]]


def remoteok(o):
    return [job("Remote OK", j["position"], j.get("company"), "Remote", j["url"], j.get("description"), j.get("tags") or [], remote=True, open_to=re.split(r"[,;/]\s*", j.get("location") or "?"))
            for j in json.loads(fetch("https://remoteok.com/api")) if j.get("position")]


def workingnomads(o):
    return [job("Working Nomads", j["title"], j["company_name"], "Remote", j["url"], j["description"], remote=True, open_to=re.split(r",\s*", j.get("location") or "?"))
            for j in json.loads(fetch("https://www.workingnomads.com/api/exposed_jobs/"))]


def weworkremotely(o):
    out = []
    for i in ET.fromstring(fetch("https://weworkremotely.com/remote-jobs.rss")).iter("item"):
        get = lambda k: i.findtext(k) or ""
        employer, _, title = get("title").partition(": ")
        # "Anywhere in the World" often stands beside a list of countries; then the list counts.
        where = [re.sub(r"[^\w\s().&'-]", "", c).strip() for c in get("country").split(",") if c.strip()] or [get("region")]
        out.append(job("We Work Remotely", title or employer, employer if title else "", "Remote", get("link") or get("guid"), get("description"), [get("type")], remote=True, open_to=where))
    return out


# ---- start-ups ----
def investors(o):
    """Job pages of start-up investors (one system, Getro): the jobs of all start-ups they have money in.
    Two questions per page: student jobs in Germany, and remote jobs in Europe; the newest 20 of each."""
    asks = [({"searchable_locations": ["Germany"], "seniority": ["internship"]}, False),
            ({"searchable_locations": ["Europe"], "work_mode": ["remote"]}, True)]
    out, errors = [], []

    def one(host):
        got = []
        for ask, remote in asks:
            code = base64.b64encode(json.dumps(ask, separators=(",", ":")).encode()).decode()
            page = fetch(f"https://{host}/jobs?filter={code}").decode("utf-8", "replace")
            data = json.loads(re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)[1])
            for j in data["props"]["pageProps"]["initialState"]["jobs"]["found"]:
                places = j.get("locations") or []
                got.append(job("Start-up", j["title"], j["organization"]["name"], ", ".join(places[:4]) or ("Remote" if remote else "Germany"), j["url"],
                               types=[j.get("seniority") or ""], market="" if remote else "de", remote=remote,
                               open_to=[p for p in places if p != "Remote"] or ["Europe"] if remote else None))
            time.sleep(1)
        return got
    with ThreadPoolExecutor(4) as pool:
        for host, task in [(h, pool.submit(one, h)) for h in o["pages"]]:
            try:
                out += task.result()
            except Exception as e:
                errors.append(f"{host}: {type(e).__name__} {e}"[:120])
    if errors:
        print("investors, not read:", "; ".join(errors))
    return out


def berlinstartupjobs(o):
    out = []
    for part in ("", "internships/"):
        for i in ET.fromstring(fetch(f"https://berlinstartupjobs.com/{part}feed/")).iter("item"):
            title, _, employer = (i.findtext("title") or "").rpartition(" // ")
            out.append(job("Berlin Startup Jobs", title or employer, employer if title else "", "Berlin", i.findtext("link"), i.findtext("description"),
                           ["internship"] if part and re.search(r"intern|prakti", fold(title)) else [], "de"))
    return out


def ycombinator(o):
    out = []
    for part in ("location/germany", "role/all/remote"):
        page = fetch(f"https://www.ycombinator.com/jobs/{part}").decode("utf-8", "replace")
        for j in json.loads(html.unescape(re.search(r'data-page="([^"]+)"', page)[1]))["props"]["jobPostings"]:
            place = j["location"] or ""
            far = re.search(r"Remote(?: \(([^)]*)\))?", place)
            german = re.search(r"\bDE\b(?! /)|, DE\b", place.split("Remote")[0]) and not re.search(r"\bUS\b", place)
            names = {"DE": "Germany", "EU": "Europe"}
            open_to = [names.get(c.strip(), c.strip()) for c in re.split(r"[;,/]", far[1])] if far and far[1] else (["USA"] if re.search(r"\bUS\b", place) else ["Worldwide"]) if far else ["Germany"] if german else ["USA"]
            out.append(job("Y Combinator", j["title"], j["companyName"], place, "https://www.ycombinator.com" + j["url"], types=[j["type"]], remote=bool(far), open_to=open_to))
    return out


def hackernews(o):
    """The monthly thread "Who is hiring?". The first line of a post reads "Company | Role | Place | REMOTE"."""
    out = []
    for i in ET.fromstring(fetch("https://hnrss.org/whoishiring/jobs?count=100")).iter("item"):
        body = i.findtext("description") or ""
        head = text_of(re.split(r"<p>|<br", body.strip().removeprefix("<p>"))[0])
        parts = [p.strip() for p in head.split("|")]
        if len(parts) < 3 or re.search(r"seeking work", head, re.I):
            continue
        rest = " | ".join(parts[1:])
        far = bool(re.search(r"\bremote\b", rest, re.I)) and not re.search(r"hybrid|on-?site", rest, re.I)
        where = [m for m in re.findall(r"worldwide|global|anywhere|\bEU\b|europe|EMEA|\bCET\b|germany|berlin|munich", rest, re.I)]
        where = ["Europe" if w.upper() == "CET" else w for w in where]
        out.append(job("Hacker News", rest[:140], parts[0], "Remote" if far else ", ".join(where) or "abroad, on site", i.findtext("link"), body,
                       remote=far, open_to=where or ["not said"] if far else None))
    return out


SOURCES = {f.__name__: f for f in (jobwatcher_student, jobwatcher_remote, arbeitnow, eures, himalayas, jobicy, remoteok, workingnomads, weworkremotely,
                                   investors, berlinstartupjobs, ycombinator, hackernews)}


# ---------------------------------------------------------------- which jobs are wanted
KINDS = [("Thesis", r"\w*thesis\b|theses\b|abschluss-?arbeit|(master|bachelor|diplom|studien)-?\s?arbeit|masterand|bachelorand|diplomand"),
         ("Working student", r"werkstud|working student|student worker|hiwi\b|studentische|studienbegleitend|student assistant|student job|studentenjob"),
         ("Internship", r"\bintern\b|\binterns\b|internship|praktik|\bpraxissemester"),
         ("Part-time", r"teilzeit(?!.{0,12}\bmoglich)|part-?\s?time|minijob|geringfugig")]
TAGS = {"Thesis": r"thesis", "Working student": r"werkstud|working student|student college|hiwi", "Internship": r"internship|\bintern\b|praktikum",
        "Part-time": r"part-?\s?time|parttime|teilzeit|minijob"}
# A list's own tag is sometimes wrong ("Senior Manager ... (12-Month Contract)" tagged "Intern"): then the title decides.
NOT_STUDENT = re.compile(r"\b(senior|manager|lead|head|director|leiter|leitung|ausbildung|azubi|apprentice\w*|duales? studi\w*|trainee)\b")


def kinds(j):
    title, tags = fold(j["title"]), " | ".join(j["types"])
    out = [k for k, r in KINDS if re.search(r, title)]
    for k, r in TAGS.items():
        if k not in out and re.search(r, tags) and (k == "Part-time" or not NOT_STUDENT.search(title)):
            out.append(k)
    if re.search(r"\b(ausbildung|azubi|duales? studi\w*)\b", title):
        return []
    return out


ABROAD = re.compile(r"\b(austria|osterreich|vienna|wien|graz|linz(?! am)|salzburg|switzerland|schweiz|suisse|zurich|geneva|geneve|basel|bern|lausanne|netherlands|nederland|amsterdam|"
                    r"rotterdam|eindhoven|utrecht|belgium|brussels|france|paris|lyon|spain|madrid|barcelona|portugal|lisbon|lisboa|italy|milan|milano|rome|poland|warsaw|krakow|czechia|"
                    r"prague|denmark|copenhagen|sweden|stockholm|norway|oslo|finland|helsinki|ireland|dublin|united kingdom|uk|london|england|scotland|hungary|budapest|romania|bucharest|"
                    r"greece|athens|bulgaria|sofia|usa|united states|new york|canada|toronto|india|bangalore|singapore|australia|luxembourg|estonia|tallinn|latvia|lithuania|croatia|slovenia|slovakia|luzern|lucerne|berner|liechtenstein|winterthur|st\.? gallen|fribourg|israel|tel aviv|turkey|istanbul|dubai|brazil|mexico|japan|tokyo|china|abroad)\b")
HOME = re.compile(r"\b(germany|deutschland|deu|berlin|munich|munchen|hamburg|cologne|koln|frankfurt|stuttgart|dusseldorf|leipzig|dresden|hannover|nuremberg|nurnberg|bremen|essen|dortmund|bonn|karlsruhe)\b|, de\b")
HYBRID = re.compile(r"\bhybrid|teilweise|on-?\s?site|vor ort|days? (a|per) week in")
REMOTE = re.compile(r"\bremote|home ?office|home based|work from (home|anywhere)|anywhere|worldwide")
# Someone who lives in Germany may do the job from there, and it isn't for Germany alone.
OPEN = re.compile(r"\b(worldwide|world|global|globally|anywhere(?! in (?!the world|europe|the eu))|europe|european union|the eu|eu|eea|emea)\b(?!.{0,20}\b(united states|us|usa)\b)")


def in_germany(j):
    place = fold(j["place"])
    if j["open_to"] is not None:
        return {fold(x) for x in j["open_to"] if x} <= {"germany", "deutschland"} and bool(j["open_to"])
    if HOME.search(place):
        return True
    return j["market"] == "de" and not ABROAD.search(place + " " + fold(j["employer"]))


def remote_abroad(j):
    """Fully remote, and open to somebody who lives in Germany, in a list that isn't about Germany only."""
    place, title = fold(j["place"]), fold(j["title"])
    if HYBRID.search(place) or HYBRID.search(title):
        return False
    if ABROAD.search(title) and not HOME.search(title) and not OPEN.search(title):
        return False                                 # "Solutions Architect - Israel"
    if j["open_to"] is None:
        # No list of countries: the place has to say it is open ("Remote, Europe"), because a full-time job in "Paris, Remote"
        # is for people in France. Student jobs are sent anyway: few say it, and asking the employer is worth it.
        return bool(REMOTE.search(place)) and (bool(OPEN.search(place)) or any(k != "Part-time" for k in kinds(j)))
    if not j["remote"]:
        return False
    where = [fold(x) for x in j["open_to"] if x]
    return any(OPEN.search(x) or x in ("germany", "deutschland") for x in where)


COMMON = {"en": "the and with you your our for will are this that have from who we what", "de": "und der die das mit fur wir sie ist ein eine auf im den werden dich",
          "fr": "le les des et vous nous pour dans une est sur avec du votre", "es": "el los las y con para una en que del por tu", "it": "il gli e per con una che di nel della sei",
          "nl": "de het een en van voor met je wij zijn op bij", "pl": "i w z na do oraz sie dla jest ze", "pt": "o os as e com para uma em voce do da que"}
COMMON = {k: set(v.split()) for k, v in COMMON.items()}
FOREIGN_TITLE = re.compile(r"\b(m/w/d|w/m/d|h/f|f/h|m/v|entwickler\w*|mitarbeiter\w*|berater\w*|kaufmann|kauffrau|vertrieb\w*|leiter\w*|ingenieur\w*|sachbearbeiter\w*|charge|responsable|ingeniero|desarrollador\w*|"
                           r"consultor|medewerker|stage|stagiaire|alternance|fur|und|pour|para|con|avec|voor)\b")
TONGUES = r"german|deutsch|french|spanish|italian|dutch|polish|portuguese|swedish|danish|norwegian|finnish|czech|hungarian|romanian|greek|turkish|russian|ukrainian|arabic|hebrew|japanese|korean|mandarin|chinese"
NEEDS = re.compile(rf"\b(fluen\w+|native|proficien\w+|business[- ]level|full professional|c1|c2)\b[^.;]{{0,30}}\b({TONGUES})\b|\b({TONGUES})[- ](speaking|speaker)\b|\b({TONGUES})\b[^.;]{{0,25}}\b(fluen\w+|native|c1|c2|required|mandatory|is a must)\b")
OPTIONAL = re.compile(r"\b(plus|bonus|nice to have|advantage|asset|preferred|desirable|ideally|not required|or (another|any)|optional)\b")


def language(text):
    words = re.findall(r"[a-z]+", fold(text))[:600]
    score = {k: sum(w in v for w in words) for k, v in COMMON.items()}
    best = max(score, key=score.get)
    return best if score[best] >= 5 else ""


def in_english(j):
    """The ad is in English and asks for no other language."""
    title = fold(j["title"])
    if FOREIGN_TITLE.search(title) or NEEDS.search(title) or re.search(rf"\b({TONGUES})\b", title):
        return False
    if j["desc"] and language(j["desc"]) not in ("en", ""):
        return False
    text = fold(j["desc"])
    return not any(not OPTIONAL.search(text[max(0, m.start() - 60):m.end() + 60]) for m in NEEDS.finditer(text))


def wanted(j, settings):
    """The label of the alert ("Internship", "Remote"...), or "" for a job that isn't wanted."""
    title = fold(j["title"])
    if any(re.search(rf"\b{re.escape(fold(w))}\b", title) for w in settings.get("skip_words", [])):
        return ""
    if settings.get("skip_freelance") and re.search(r"\b(contractor|freelance\w*)\b", " ".join(j["types"]) + " " + title):
        return ""
    found = kinds(j)
    if in_germany(j):
        return " / ".join(found)
    if remote_abroad(j) and in_english(j):
        return " / ".join(["Remote", *found])
    return ""


def key(j):
    """The same job in two lists, or with other gender tags, is one job."""
    t = re.sub(r"\([^)]*\b[mwdfx]\b[^)]*\)|\b[mwfdxh]\s?[/|]\s?[mwfdxh](\s?[/|]\s?[mwfdxh])?\b|:?\*?in(nen)?\b(?=[^a-z]|$)", " ", fold(j["title"]))
    e = re.sub(r"\b(gmbh|ag|se|co|kg|kgaa|inc|ltd|llc|bv|sa|group|e ?v)\b", " ", fold(j["employer"]))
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
    return {"title": f"{j['label']}: {j['title']}"[:200], "message": " · ".join(x for x in (j["employer"], j["place"], j["source"]) if x)[:500],
            "click": j["url"], "tags": ["earth_africa" if j["label"].startswith("Remote") else "de"]}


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
                print(f"  {w}: {j['title'][:75]} | {j['employer'][:28]} | {j['place'][:30]} | {', '.join((j['open_to'] or [])[:3])}")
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
