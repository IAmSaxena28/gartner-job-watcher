#!/usr/bin/env python3
"""
Job watcher: checks the careers sites in config.json and sends a Telegram alert when an
internship you can go for opens in India.

    python3 scraper.py                     normal run: checks the sites that are due, sends alerts
    python3 scraper.py --force             check every site now, even if it is not due yet
    python3 scraper.py --dry-run           check every site, print what would be sent, save nothing
        --worldwide                        ...and list internships everywhere, to prove the readers work
        --only fidelity                    ...only sites whose id contains this word
    python3 scraper.py --add "Company" URL add a company to config.json (then use --dry-run --only)
    python3 scraper.py --test-alert        "connected" message on every configured channel
    python3 scraper.py --sample-alert      one made-up job alert, clearly marked TEST
    python3 scraper.py --telegram-chat-id  print your Telegram chat id (after messaging your bot)

Files: rules.py = what counts and what the posting says, sites.py = reading each kind of site,
messages.py = the wording. seen_jobs.json is the memory (committed); runtime.json is a scratchpad
of check times (kept in the GitHub Actions cache, never committed).
"""
from __future__ import annotations

import json
import os
import re
import smtplib
import subprocess
import sys
import traceback
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.mime.text import MIMEText
from pathlib import Path

import messages
from rules import Job, decide, in_area, match_role
from sites import HumanCheck, KINDS, Site, SiteError, load_sites

ROOT = Path(__file__).resolve().parent
CONFIG_FILE, STATE_FILE, RUNTIME_FILE = ROOT / "config.json", ROOT / "seen_jobs.json", ROOT / "runtime.json"
IST = timezone(timedelta(hours=5, minutes=30))
EARLY = timedelta(minutes=5)             # triggers are never exactly on time: accept a check this much early


def now() -> datetime:
    return datetime.now(timezone.utc)


def parse(ts: str | None) -> datetime | None:
    return datetime.fromisoformat(ts) if ts else None


def stamp(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def load_dotenv() -> None:
    """Minimal .env loader for local runs (GitHub Actions uses secrets instead)."""
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


# --------------------------------------------------------------------------- sending

def http_post_form(url: str, fields: dict) -> None:
    data = urllib.parse.urlencode(fields).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=30) as r:
        r.read()


def _telegram(subject: str, rich: str) -> None:
    for part in messages.split_long(rich):
        http_post_form(f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage", {
            "chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": part, "parse_mode": "HTML",
            "disable_web_page_preview": "true"})


def _email(subject: str, rich: str) -> None:
    user = os.environ["SMTP_USER"]
    msg = MIMEText(messages.plain(rich))
    msg["Subject"], msg["From"], msg["To"] = subject, user, os.getenv("EMAIL_TO") or user
    with smtplib.SMTP_SSL(os.getenv("SMTP_HOST", "smtp.gmail.com"), 465, timeout=30) as s:
        s.login(user, os.environ["SMTP_PASSWORD"])
        s.send_message(msg)


def _whatsapp(subject: str, rich: str) -> None:
    q = urllib.parse.urlencode({"phone": os.environ["CALLMEBOT_PHONE"], "text": messages.plain(rich)[:1500],
                                "apikey": os.environ["CALLMEBOT_APIKEY"]})
    urllib.request.urlopen(f"https://api.callmebot.com/whatsapp.php?{q}", timeout=30).read()


CHANNELS = [
    ("Telegram", ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"), _telegram),
    ("Email", ("SMTP_USER", "SMTP_PASSWORD"), _email),
    ("WhatsApp", ("CALLMEBOT_PHONE", "CALLMEBOT_APIKEY"), _whatsapp),
]


def notify(subject: str, rich: str, dry: bool = False) -> bool:
    """Send on every configured channel. One failing never stops the others. True if at least one worked."""
    configured = [(n, fn) for n, keys, fn in CHANNELS if all(os.getenv(k) for k in keys)]
    if dry or (not configured and not os.getenv("GITHUB_ACTIONS")):
        print("\n" + "=" * 70 + f"\n[MESSAGE] {subject}\n{messages.plain(rich)}\n" + "=" * 70)
        return True
    if not configured:
        print("  !! No alert channel configured (add the TELEGRAM_* secrets).", file=sys.stderr)
        return False
    delivered = False
    for name, fn in configured:
        try:
            fn(subject, rich)
            delivered = True
        except Exception as e:  # noqa: BLE001  (never print the URL: it contains the bot token)
            print(f"  !! {name} delivery failed: {type(e).__name__} {getattr(e, 'code', '')}", file=sys.stderr)
    return delivered


# --------------------------------------------------------------------------- memory

def migrate(state: dict) -> dict:
    """Version 1 stored bare Gartner ids. Now every id carries its site: "gartner:116121"."""
    if state.get("version") == 2:
        return state
    jobs = {}
    for old_id, r in state.get("jobs", {}).items():
        r = dict(r)
        r["decision"] = "old:sent" if r.get("decision") in ("match", "stretch") else "old:skipped"
        jobs[f"gartner:{old_id}"] = r
    out = {"version": 2, "jobs": jobs, "outages": {}}
    if state.get("last_heartbeat"):
        out["last_checkin"] = state["last_heartbeat"]
    return out


def read_json(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def dump(data: dict) -> str:
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write(path: Path, text: str) -> None:
    tmp = path.with_suffix(".tmp")           # never leave a half-written file behind
    tmp.write_text(text)
    tmp.replace(path)


def push_state() -> bool:
    """On GitHub: commit and push seen_jobs.json right now, so a later crash can't undo it."""
    if not os.getenv("GITHUB_ACTIONS"):
        return True

    def git(*args: str) -> int:
        return subprocess.run(["git", "-c", "user.name=github-actions[bot]", "-c",
                               "user.email=41898282+github-actions[bot]@users.noreply.github.com", *args], cwd=ROOT).returncode
    git("add", STATE_FILE.name)
    if git("diff", "--cached", "--quiet") != 0:
        git("commit", "-q", "-m", "Update seen jobs")
    branch = os.getenv("GITHUB_REF_NAME", "main")
    for _ in range(3):
        if git("pull", "-q", "--rebase", "origin", branch) == 0 and git("push", "-q", "origin", f"HEAD:{branch}") == 0:
            return True
    print("::warning::could not push seen_jobs.json; will try again")
    return False


# --------------------------------------------------------------------------- the watcher

class Watcher:
    def __init__(self, cfg: dict, state: dict, runtime: dict, *, dry: bool = False):
        self.cfg, self.state, self.runtime, self.dry = cfg, migrate(state), runtime, dry
        self.state.setdefault("jobs", {})
        self.state.setdefault("outages", {})
        self.saved = dump(state)
        self.undelivered = 0
        self.reopened: set[str] = set()

    # -- saving

    def save(self) -> None:
        """Write and push seen_jobs.json, only if something worth remembering changed."""
        text = dump(self.state)
        if self.dry or text == self.saved:
            return
        write(STATE_FILE, text)
        self.saved = text
        push_state()

    def send(self, subject: str, rich: str) -> bool:
        return notify(subject, rich, self.dry)

    # -- timing

    def rt(self, site: Site) -> dict:
        return self.runtime.setdefault("sites", {}).setdefault(site.id, {})

    def is_due(self, site: Site) -> bool:
        next_try = parse(self.rt(site).get("next_try"))
        return next_try is None or now() >= next_try - EARLY

    def note_result(self, site: Site, error: Exception | None) -> None:
        """Book-keeping after a check: when to try next, and whether to send ❌ / ✅."""
        rt, t = self.rt(site), now()
        day_ago = t - timedelta(hours=24)
        rt["history"] = [h for h in rt.get("history", []) if parse(h[0]) > day_ago] + [[stamp(t), error is None]]
        if error is None:
            rt.update(last_ok=stamp(t), next_try=stamp(t + timedelta(minutes=site.checks["every_minutes"])))
            for k in ("first_fail", "fails", "error", "blocked"):
                rt.pop(k, None)
            if site.id in self.state["outages"]:
                if self.send(f"✅ {site.name} is working again", messages.recovered(site)):
                    del self.state["outages"][site.id]
                    self.save()
            return

        first_fail = parse(rt.setdefault("first_fail", stamp(t)))
        rt.update(fails=rt.get("fails", 0) + 1, error=str(error)[:300], blocked=isinstance(error, HumanCheck))
        wait = max(site.checks["retry_after_failure_minutes"] * 60, getattr(error, "retry_after", 0))
        rt["next_try"] = stamp(t + timedelta(seconds=wait))
        # Count from the last good check. A site checked only every 6 hours is naturally "old" when its
        # first failure happens, so there the clock starts at most one hour before that failure.
        down_since = max(parse(rt.get("last_ok")) or first_fail, first_fail - timedelta(hours=1))
        long_enough = t - down_since >= timedelta(hours=site.checks["alert_after_hours_down"]) - EARLY
        if long_enough and rt["fails"] >= 2 and site.id not in self.state["outages"]:
            if self.send(f"❌ {site.name}: can't check it", messages.down(site, rt, down_since.astimezone(IST))):
                self.state["outages"][site.id] = stamp(down_since)
                self.save()

    # -- one site

    def check(self, site: Site) -> None:
        cache = self.rt(site).setdefault("cache", {})
        jobs = site.list_jobs(cache)
        more = f" (the newest of {site.listed})" if not cache.get("complete", True) else ""
        print(f"{site.name}: read {len(jobs)} posting(s){more}")
        if cache.get("complete", True):                # a job missing from a partial list is not gone
            listed = {j.id for j in jobs}
            self.mark_presence(site, listed)
            unopened = self.rt(site).get("unopened", {})
            for gone in [i for i in unopened if i not in listed]:
                del unopened[gone]
        for job in jobs:
            self.handle(site, job)

    def mark_presence(self, site: Site, listed: set[str]) -> None:
        """Remember since when a job has been gone, so a job that really comes back counts as reopened.
        Only runs after a successful check, so an outage never makes old jobs look new."""
        today, records = now().date(), self.state["jobs"]
        for key in [k for k in records if k.startswith(site.id + ":")]:
            r = records[key]
            if "last_seen" in r:                       # from version 1: only kept so nothing is sent twice
                if (today - datetime.fromisoformat(r["last_seen"]).date()).days > 90:
                    del records[key]
            elif key.split(":", 1)[1] in listed:
                gone = r.pop("gone_since", None)
                if gone and (today - datetime.fromisoformat(gone).date()).days > self.cfg["reopen_after_days"]:
                    del records[key]                   # looked at afresh, and alerted again if it still fits
                    self.reopened.add(key)
            elif (today - datetime.fromisoformat(r.setdefault("gone_since", today.isoformat())).date()).days > 90:
                del records[key]

    def handle(self, site: Site, job: Job) -> None:
        key, records = f"{site.id}:{job.id}", self.state["jobs"]
        if records.get(key, {}).get("decision") not in (None, "old:skipped"):
            return                                     # already dealt with
        role, _ = match_role(job, site.company, self.cfg)
        if not role and not site.open_every_job:
            return                                     # e.g. a full-time job: not stored, nothing to remember
        if role and in_area(job, site.company) is False:
            return
        problems = self.rt(site).setdefault("unopened", {})
        if job.text is None:
            try:
                site.open_job(job)
            except HumanCheck:
                raise
            except SiteError as e:                     # one broken page must not hide the other jobs
                problems[job.id] = [job.title, str(e), job.url]
                print(f"  could not open {key} {job.title}: {e}")
                return
        problems.pop(job.id, None)
        d = decide(job, site.company, self.cfg)
        record = {"title": job.title, "url": job.url, "location": job.location, "decision": d.kind,
                  "reason": d.reason, "first_seen": now().date().isoformat()}
        print(f"  {key} {job.title} [{job.location or 'location not stated'}] -> {d.kind.upper()} {d.reason}")
        if d.kind == "alert":
            subject, rich = messages.alert(job, d, site.company, self.cfg, reopened=key in self.reopened)
            if not self.send(subject, rich):
                self.undelivered += 1                  # not saved, so the next run tries again
                return
            record["labels"] = d.labels
        records[key] = record
        if d.kind != "skip":
            self.save()                                # right away: a crash after this can't repeat the alert

    # -- the whole run

    def run(self, sites: list[Site], *, force: bool = False) -> None:
        due = [s for s in sites if force or self.is_due(s)]
        checkin = self.checkin_due() and not self.dry
        if not due and not checkin:
            print("Nothing is due yet. (Extra triggers are fine: each site is only checked when it is time.)")
            return
        self.runtime.setdefault("since", stamp(now()))
        for site in due:
            error: Exception | None = None
            try:
                self.check(site)
            except SiteError as e:
                error = e
            except Exception as e:  # noqa: BLE001     one site's bug must not stop the others
                traceback.print_exc()
                error = RuntimeError(f"unexpected {type(e).__name__}: {e}")
            if error:
                print(f"::warning::{site.name}: check failed: {error}")
            self.note_result(site, error)
        self.save()
        if checkin and self.send("☀️ Daily check-in", messages.checkin(sites, self.state, self.runtime, self.cfg, now().astimezone(IST))):
            self.state["last_checkin"] = now().astimezone(IST).date().isoformat()
            self.save()

    def checkin_due(self) -> bool:
        t = now().astimezone(IST)
        return t.hour >= self.cfg["checkin_hour_ist"] and self.state.get("last_checkin") != t.date().isoformat()


# --------------------------------------------------------------------------- commands

def option(name: str) -> str | None:
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv and sys.argv.index(name) + 1 < len(sys.argv) else None


def compact_json(cfg: dict) -> str:
    """config.json style: one word list per line, everything else indented."""
    return re.sub(r"\[\s+((?:\"(?:[^\"\\]|\\.)*\",?\s+)+)\]",
                  lambda m: "[" + re.sub(r",\s+", ", ", m.group(1).strip()) + "]",
                  json.dumps(cfg, indent=2, ensure_ascii=False)) + "\n"


def add_company(name: str, url: str) -> None:
    cfg = json.loads(CONFIG_FILE.read_text())
    existing = next((c for c in cfg["companies"] if c["name"].lower() == name.lower()), None)
    if any(url == (s if isinstance(s, str) else s["url"]) for c in cfg["companies"] for s in c["sites"]):
        sys.exit("That link is already being watched.")
    if existing:
        existing["sites"].append({"url": url})
    else:
        cfg["companies"].append({"name": name, "sites": [{"url": url}]})
    try:
        new = load_sites(cfg)[-1] if not existing else next(s for s in load_sites(cfg) if s.url == url)
    except ValueError as e:
        sys.exit(f"Not added. {e}\nKinds of site I can read: {', '.join(k.kind for k in KINDS)}")
    (existing or cfg["companies"][-1])["sites"][-1]["id"] = new.id       # fixed forever, even if the list is reordered
    write(CONFIG_FILE, compact_json(cfg))
    print(f"Added {name} ({new.kind}). Now try it:\n  python3 scraper.py --dry-run --worldwide --only {new.id}")


def telegram_chat_id() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        sys.exit("Put TELEGRAM_BOT_TOKEN in .env first.")
    with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getUpdates", timeout=30) as r:
        updates = json.loads(r.read().decode()).get("result", [])
    chats = {u["message"]["chat"]["id"]: u["message"]["chat"].get("first_name", "") for u in updates if "message" in u}
    if not chats:
        sys.exit("No messages found. Open your bot in Telegram, press Start / send 'hi', then rerun.")
    for cid, name in chats.items():
        print(f"TELEGRAM_CHAT_ID={cid}   ({name})")


def sample_alert(cfg: dict, sites: list[Site]) -> bool:
    site = next((s for s in sites if s.company["contact"] == "friend"), sites[0])
    job = Job(id="TEST-000", title="Technology Summer Internship 2027 - India", url="https://example.com/not-a-real-job",
              location="Gurgaon Office", in_area=True, text=(
                  "This is a made-up posting used to test the alert.\nDuration: 10 weeks\nStart date: May 2027\n"
                  "Stipend: INR 50,000 per month\nOpen to undergraduate students graduating in 2028.\n"
                  "A graduate offer will be extended to interns who perform well.\nClosing date: 31 January 2027"))
    subject, rich = messages.alert(job, decide(job, site.company, cfg), site.company, cfg)
    return notify(f"TEST {subject}", messages.TEST_BANNER + rich)


def github_output(name: str, value: str) -> None:
    if os.getenv("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"{name}={value}\n")


def main() -> int:
    load_dotenv()
    if "--telegram-chat-id" in sys.argv:
        telegram_chat_id()
        return 0
    if "--add" in sys.argv:
        i = sys.argv.index("--add")
        if len(sys.argv) < i + 3:
            sys.exit('Usage: python3 scraper.py --add "Company name" https://link-to-its-job-list')
        add_company(sys.argv[i + 1], sys.argv[i + 2])
        return 0
    if "--push-state" in sys.argv:
        return 0 if push_state() else 1

    cfg = json.loads(CONFIG_FILE.read_text())
    sites = load_sites(cfg)
    if "--test-alert" in sys.argv:
        return 0 if notify("Job watcher test", "✅ <b>Job watcher</b> is connected. Alerts will arrive here.") else 1
    if "--sample-alert" in sys.argv:
        return 0 if sample_alert(cfg, sites) else 1
    only = option("--only")
    if only:
        sites = [s for s in sites if only.lower() in s.id]
        if not sites:
            sys.exit(f"No site id contains {only!r}.")

    dry = "--dry-run" in sys.argv
    if dry and "--worldwide" in sys.argv:
        return worldwide(sites, cfg)
    w = Watcher(cfg, read_json(STATE_FILE), read_json(RUNTIME_FILE), dry=dry)
    before = dump(w.runtime)
    try:
        w.run(sites, force=dry or "--force" in sys.argv)
    finally:
        if not dry and dump(w.runtime) != before:
            write(RUNTIME_FILE, dump(w.runtime))
            github_output("ran", "true")               # tells the workflow to keep the new check times
    if dry:
        print(messages.plain(messages.checkin(sites, w.state, w.runtime, cfg, now().astimezone(IST))))
    failed = [s.name for s in sites if w.rt(s).get("fails")]
    print(f"Done. Sites failing right now: {', '.join(failed) or 'none'}.")
    if w.undelivered:
        print(f"::error::{w.undelivered} alert(s) could not be delivered; the next check tries again.")
        return 1
    return 0


def worldwide(sites: list[Site], cfg: dict) -> int:
    """Dry run that ignores the India filter: shows the internships found anywhere, and the decision for each."""
    bad = 0
    for site in sites:
        print(f"\n### {site.name}")
        try:
            jobs = [j for j in site.internships_worldwide() if match_role(j, site.company, cfg)[0]]
            print(f"{len(jobs)} internship(s) anywhere in the world")
            for j in jobs:
                if j.text is None and site.open_every_job:
                    site.open_job(j)
                d = decide(j, site.company, cfg) if j.text is not None else None
                print(f"  {j.id}  {j.title}  [{j.location or 'location not stated'}]" + (f"  job type: {j.job_type}" if j.job_type else "")
                      + (f"  -> {d.kind.upper()}: {d.reason}" if d else "  -> SKIP: outside India" if in_area(j, site.company) is False else ""))
        except SiteError as e:
            bad += 1
            print(f"  FAILED: {e}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
