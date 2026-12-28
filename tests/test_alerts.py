"""python tests/test_alerts.py   (made-up jobs, no internet)"""
import io
import sys
import urllib.error
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import alerts as a

bad = 0


def check(name, got, want):
    global bad
    if got != want:
        bad += 1
        print("WRONG", name, "\n  got ", got, "\n  want", want)


S = {"skip_words": [], "singles_per_run": 3, "singles_per_day": 100, "messages_per_day": 200}
j = lambda title, employer="Universität Musterstadt", place="Berlin", market="de", desc="": a.job("x", title, employer, place, "https://example.com/1", desc, market)
w = lambda *p, **k: a.wanted(j(*p, **k), S)
YES = "Research assistant"

for title in ("Studentische Hilfskraft (m/w/d)", "Studentische Hilfskräfte im Bereich Akustik", "Studentische*r Mitarbeiter*in Labor", "Studentische Beschäftigung mit 40 Monatsstunden",
              "Studentische oder wissenschaftliche Hilfskraft", "Student assistant (80 hours per month)", "Student or Research Assistant (f/m/d)"):
    check(title, w(title), YES)
for title in ("HiWi: Python", "Wissenschaftliche Hilfskraft (w/m/d)", "Student Research Assistant", "Research Assistant (m/f/d) Biology", "SHK Data Science"):
    check("whoever the employer is: " + title, w(title, "Muster GmbH"), YES)
for title in ("Hilfskraft Produktion (m/w/d) dringend", "Werkstudent Einkauf", "Praktikum HR", "Data Engineer", "Masterarbeit Akustik", "Personal Assistant", "Professur für Statistik"):
    check("not: " + title, w(title), "")
check("student help in a shop", w("Studentische Hilfskraft Verkauf", "Muster Möbel GmbH"), "")
check("employer not named", w("Studentische Hilfskraft", ""), YES)
for title in ("Wissenschaftliche:r Mitarbeiter:in (m/w/d)", "Research Associate", "PhD Student / Research Assistant (f/m/d)", "Research Assistant/Doctoral Student", "Research Assistant (m/w/d), EG 13 TV-H"):
    check("needs a master's degree: " + title, w(title), "")
check("needs a master's degree, says the ad", w("Research Assistant (m/f/d)", desc="Salary group E 13 TV-L, full time"), "")
check("switched on", a.wanted(j("Wissenschaftliche Mitarbeiterin"), {**S, "graduates": True}), "Research associate")
check("Switzerland", w("Student Research Assistant", "Universität St.Gallen", "St.Gallen"), "")
check("Switzerland, no place", w("Studentische Mitarbeiterin", "Hochschule Luzern", ""), "")
check("Paris", w("Research Assistant", place="Paris, France", market="fr"), "")
check("own skip words", a.wanted(j("Studentische Hilfskraft Chemie"), {**S, "skip_words": ["chemie"]}), "")
# One job in two lists
check("same job", a.key(j("Zittau Studentische Hilfskraft Simulation", "Fraunhofer", "Zittau, Germany")) == a.key(j("Studentische Hilfskraft (m/w/d): Simulation", "Fraunhofer-Gesellschaft e.V.", "Saxony, Germany")), True)
check("other job", a.key(j("Studentische Hilfskraft Labor")) == a.key(j("Studentische Hilfskraft Archiv")), False)


def run(state, now, lists, post, settings=None):
    out = io.StringIO()
    with redirect_stdout(out):
        a.check(settings or {**S, "source": {n: {"minutes": 60} for n in lists}}, state, now, lambda s, due: [(n, *lists[n]) for n in due], post)
    return out.getvalue()


# The first run is silent (one message), then only what is new; bundles keep every link; nothing is lost when ntfy refuses
sent, state, t0 = [], {}, datetime(2026, 12, 1, 8, tzinfo=timezone.utc)
many = lambda n, m=0: [a.job("x", f"HiWi Nummer{i}", "Muster GmbH", "Berlin", f"https://example.com/{i}", market="de") for i in range(m, n)]
run(state, t0, {"one": (many(5), None)}, sent.append)
m = a.single({"label": "Research assistant", "title": "Studentische Hilfskraft Daten", "employer": "Universität Musterstadt", "place": "Berlin", "url": "https://example.com/1", "source": "hochschul-job.de"})
check("the jobs page can read an alert", (m["title"], m["message"].split("\n"), m["click"]), ("🔬 HiWi · Universität Musterstadt", ["Studentische Hilfskraft Daten", "📍 Berlin", "via hochschul-job.de"], "https://example.com/1"))
check("a notice is no job", " · " in a.single({"label": "Notice", "title": "x can't be read any more", "employer": "e", "place": "", "url": "https://ntfy.sh", "source": "job alerts"})["title"], False)
check("first run", (len(sent), "it works" in sent[0]["title"]), (1, True))
run(state, t0 + timedelta(minutes=15), {"one": (many(6), None)}, sent.append)
check("not due yet", len(sent), 1)
run(state, t0 + timedelta(minutes=60), {"one": (many(6), None)}, sent.append)
check("one new job", (len(sent), sent[-1]["click"]), (2, "https://example.com/5"))
run(state, t0 + timedelta(hours=2), {"one": (many(40), None)}, sent.append)
check("three single, the rest in lists", (sum("click" in m for m in sent[2:]), all(any(f"https://example.com/{i}\n" in m["message"] + "\n" or m.get("click") == f"https://example.com/{i}" for m in sent[2:]) for i in range(6, 40))), (3, True))
check("ntfy's size limit", max(len(m["message"].encode()) for m in sent) < 4096, True)


def refuse(m):
    raise urllib.error.HTTPError("https://ntfy.sh", 429, "Too many", {}, None)


run(state, t0 + timedelta(hours=3), {"one": (many(42), None)}, refuse)
check("refused: kept", len(state["queue"]), 2)
n = len(sent)
run(state, t0 + timedelta(hours=4), {"one": (many(42), None)}, sent.append)
check("sent later, once", (len(sent) - n, state["queue"]), (2, []))
# A list added later is silent the first time; a broken list doesn't stop the others and isn't marked as read
n = len(sent)
out = run(state, t0 + timedelta(hours=6), {"one": ([], "HTTPError 500"), "two": (many(60, 50), None)}, sent.append)
check("new list, broken list", (len(sent) - n, "NOT READ" in out, state["failed"]), (0, True, {"one": 1}))
n = len(sent)
run(state, t0 + timedelta(hours=7.5), {"one": (many(43), None), "two": (many(60, 50), None)}, sent.append)
check("back again: what came meanwhile is sent", (len(sent) - n, state["failed"]), (1, {}))
print("all ok" if not bad else f"{bad} wrong")
sys.exit(bool(bad))
