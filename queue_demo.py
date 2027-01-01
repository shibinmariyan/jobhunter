import json
import uuid
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

from packet import render
from sources import canonical, now

EXCLUDED = {"example excluded"}
TARGET = 10


def fixtures():
    base = dict(title="Senior React Engineer", location="India remote", salary=None,
                posted=None, status="OPEN", history=None, eligible=True, entity=True,
                fee=False, notice_limit=None, requirements={"React":"E03", "TypeScript":"E03"})
    for i, (name, changes) in enumerate([
        ("Example Studio", {}), ("Sample Works", {}), ("Demo Tools", {}),
        ("Test Labs", {}), ("Example Excluded", {}), ("Mock Data", {"history":"SUBMITTED"}),
        ("Trial Cloud", {"status":"UNKNOWN"}), ("Sample Bank", {"status":"CLOSED"}),
        ("Demo Group", {"entity":False}), ("Mock Apps", {"notice_limit":30}),
        ("Trial Systems", {"eligible":None}), ("Sample Web", {"fee":True}),
    ]):
        job = dict(base, employer=name, req=f"R{i}", url=f"https://jobs.example.org/{i}", **changes)
        yield job
        if i == 0:
            yield dict(job, url=job["url"]+"?utm_source=feed")
            yield dict(job, url="https://ats.example.org/R0")


def evaluate(j):
    if j["history"]:
        return "History", j["history"]
    if j["employer"].casefold() in EXCLUDED:
        return "Skip", "Excluded employer"
    if j["status"] == "CLOSED":
        return "Skip", "Closed"
    if j["status"] != "OPEN":
        return "Hold", "Is the blocked listing still open?"
    if j["eligible"] is False or (j["notice_limit"] is not None and j["notice_limit"] < 60):
        return "Skip", "Eligibility or notice mismatch"
    if not j["entity"] or j["fee"]:
        return "Hold", "Can the employing entity and fee-free process be verified?"
    if j["eligible"] is not True:
        return "Hold", "Can the employer hire in India?"
    if j["requirements"] != {"React":"E03","TypeScript":"E03"}:
        return "Hold", "Which evidence supports the requirements?"
    return "Pursue", "React and TypeScript supported by E03"


def prepare(db, root):
    with db:
        db.execute("BEGIN IMMEDIATE")
        created = now()
        jobs = {}
        urls = {}
        for job in fixtures():
            key = job["employer"].casefold()+"|"+job["req"]
            link = canonical(job["url"])
            if urls.setdefault(link,key) != key:
                raise ValueError("Conflicting requisitions")
            item = jobs.setdefault(key, dict(job, aliases=[]))
            item["aliases"].append(job["url"])
        count = 0
        for key, j in jobs.items():
            group, reason = evaluate(j)
            if group == "Pursue":
                fresh = db.execute("INSERT OR IGNORE INTO seen VALUES(?,?)",(key,created)).rowcount
                count += fresh
                group = "New Pursue" if fresh else "Reserve"
            j.update(group=group, reason=reason)
        packet = render(root, next(iter(jobs.values())) | {"group":"Pursue"})
        report = dict(id=str(uuid.uuid4()), created=created, new=count, gap=TARGET-count,
                      jobs=list(jobs.values()), packet=packet.name)
        db.execute("INSERT INTO run VALUES(?,?,?)",(report["id"],created,json.dumps(report)))
        return report


def dashboard(report, root):
    stamp = datetime.fromisoformat(report["created"]).astimezone(ZoneInfo("Asia/Kolkata"))
    page = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
<title>Job Hunter · Review queue</title>
<style>
body{{margin:5% auto;padding:0 5%;max-width:950px;background:#f4f6f8;color:#152f39;font:16px/1.55 system-ui}}
header,article{{padding:1.3rem;background:white;border-radius:12px;margin-bottom:10px}}
header{{background:#113d43;color:white}}h1,p{{margin:.3rem 0}}h2{{font-size:1.2rem;margin:2rem 0 .6rem}}
a{{color:#00635a;margin-right:18px}}small{{color:#506371}}strong{{display:block}}
</style><header>JOB HUNTER &nbsp; / &nbsp; SYNTHETIC DEMO
<h1>{report['new']} new of {TARGET} &nbsp; · &nbsp; Gap {report['gap']}</h1>
{stamp:%d %b %Y, %H:%M IST} &nbsp; · &nbsp; 0 external checks &nbsp; · &nbsp; No live vacancies</header>
<h2>Engineering draft for Example Studio</h2><article>"""
    for file in ["resume.docx","resume.pdf","audit.json"]:
        page += f'<a href="{report["packet"]}/{file}">{file}</a>'
    page += "</article>"
    for group in ["New Pursue","Reserve","Hold","Skip","History"]:
        rows = [j for j in report["jobs"] if j["group"] == group]
        page += f"<h2>{group} ({len(rows)})</h2>"
        for j in rows:
            page += f"""<article><strong>{escape(j['employer'])} — {escape(j['title'])}</strong>
<small>{escape(j['location'])} · {j['status']} · Pay and posting date unknown</small>
<p>{escape(j['reason'])}</p></article>"""
    (root/"index.html").write_text(page+"</html>")
