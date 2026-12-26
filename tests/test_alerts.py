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


S = {"skip_words": [], "skip_freelance": True, "singles_per_run": 3, "singles_per_day": 100, "messages_per_day": 200}
EN = "We are looking for you. You will work with our team and have the time to learn what we do for the customers that we serve."
DE = "Wir suchen dich für unser Team. Du arbeitest mit den Kunden und hast Zeit, die Produkte und das Team kennen zu lernen, die wir im Haus haben."
FR = "Nous cherchons une personne pour notre équipe. Vous travaillez avec les clients et vous êtes dans une entreprise qui aime le travail."
j = lambda title, place="Berlin", market="de", desc="", types=(), remote=False, open_to=None, employer="Muster GmbH": a.job("x", title, employer, place, "https://example.com/1", desc, types, market, remote, open_to)
w = lambda *p, **k: a.wanted(j(*p, **k), S)

# Germany: student and part-time jobs, every field, every language
check("working student", w("Werkstudent Maschinenbau (m/w/d)", desc=DE), "Working student")
check("internship", w("Praktikum HR (m/w/d)"), "Internship")
check("thesis", w("Masterarbeit im Bereich Akustik"), "Thesis")
check("part-time", w("Kassierer (m/w/d) in Teilzeit"), "Part-time")
check("part-time tag", w("Office Assistant", types=["parttime permanent"]), "Part-time")
check("full-time in Germany", w("Data Engineer (m/w/d)"), "")
check("full-time remote for Germany only", w("Data Engineer", place="Remote", remote=True, open_to=["Germany"], desc=EN), "")
check("part-time remote for Germany only", w("Data Analyst part-time", place="Remote", remote=True, open_to=["Germany"]), "Part-time")
check("small town", w("Werkstudent Einkauf", place="Bad Salzungen"), "Working student")
check("no place", w("Werkstudent Einkauf", place=""), "Working student")
check("wrong tag", w("Senior Manager, Trade Marketing (12-Month Contract)", types=["Intern"]), "")
check("apprenticeship", w("Ausbildung zum Industriekaufmann", types=["hilfstätigkeit / student", "internship"]), "")
check("internal is no intern", w("Internal Auditor"), "")
check("Swiss university", w("Studentische Mitarbeiterin Website", place="", employer="Hochschule Luzern"), "")
# Abroad: fully remote, may be done from Germany, English
far = dict(place="Remote", market="", remote=True, desc=EN)
check("Europe", w("Accountant", open_to=["Europe"], **far), "Remote")
check("world", w("Nurse Educator", open_to=["Anywhere in the World"], **far), "Remote")
check("several countries with Germany", w("Designer", open_to=["Spain", "Germany"], **far), "Remote")
check("without Germany", w("Designer", open_to=["Spain", "France"], **far), "")
check("USA", w("Designer", open_to=["USA"], **far), "")
check("anywhere in the US", w("Designer", open_to=["Anywhere in PT", "MT", "ET in the United States"], **far), "")
check("remote internship", w("Marketing Intern", open_to=["Europe"], **far), "Remote / Internship")
check("on site abroad", w("Marketing Intern", place="Paris, France", market="fr", desc=EN), "")
check("student job, remote abroad", w("Founder Associate Intern", place="Zürich, Remote", remote=True), "Remote / Internship")
check("full-time, Paris remote", w("Accountant", place="Paris, Remote", market="fr", remote=True, desc=EN), "")
check("hybrid", w("Marketing Intern", place="Vienna, Hybrid", remote=True), "")
check("French ad", w("Comptable", open_to=["Europe"], **{**far, "desc": FR}), "")
check("needs French", w("Support Agent", open_to=["Europe"], **{**far, "desc": EN + " Fluent French is needed."}), "")
check("German a plus", w("Support Agent", open_to=["Europe"], **{**far, "desc": EN + " Fluent German is a plus."}), "Remote")
check("language in the title", w("German-speaking Sales Agent", open_to=["Europe"], **far), "")
check("country in the title", w("Solutions Architect - Israel", open_to=["EMEA"], **far), "")
check("freelance", w("Designer", types=["Contractor"], open_to=["Europe"], **far), "")
check("own skip words", a.wanted(j("Werkstudent Sales"), {**S, "skip_words": ["sales"]}), "")
# One job in two lists
check("same job", a.key(j("Werkstudent (m/w/d) Einkauf")) == a.key(j("Werkstudent Einkauf (w/m/d)", employer="Muster")), True)
check("other job", a.key(j("Werkstudent Einkauf")) == a.key(j("Werkstudent Verkauf")), False)


def run(state, now, lists, post, settings=None):
    out = io.StringIO()
    with redirect_stdout(out):
        a.check(settings or {**S, "source": {n: {"minutes": 60} for n in lists}}, state, now, lambda s, due: [(n, *lists[n]) for n in due], post)
    return out.getvalue()


# The first run is silent (one message), then only what is new; bundles keep every link; nothing is lost when ntfy refuses
sent, state, t0 = [], {}, datetime(2026, 12, 1, 8, tzinfo=timezone.utc)
many = lambda n, m=0: [a.job("x", f"Werkstudent Nummer{i}", "Muster GmbH", "Berlin", f"https://example.com/{i}", market="de") for i in range(m, n)]
run(state, t0, {"one": (many(5), None)}, sent.append)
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
