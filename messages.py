"""All the wording. Messages are Telegram HTML; `plain` turns them into text for email and the terminal."""
from __future__ import annotations

import html
import re
from datetime import datetime, timedelta

from rules import clip

TEST_BANNER = "🧪🧪 <b>TEST. NOT A REAL JOB.</b> 🧪🧪\nThis is what a real alert will look like.\n\n"
NOT_STATED = "not stated"
e = html.escape


def plain(rich: str) -> str:
    rich = re.sub(r'<a href="([^"]+)">([^<]*)</a>', r"\2: \1", rich)
    return html.unescape(re.sub(r"</?(?:b|i|code|a)\b[^>]*>", "", rich))


def split_long(rich: str, limit: int = 4000) -> list[str]:
    """Telegram refuses messages over 4096 characters. Split between lines (every tag closes on its own line)."""
    parts, current = [], ""
    for line in rich.split("\n"):
        if current and len(current) + len(line) + 1 > limit:
            parts.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    return parts + [current]


def link(url: str, text: str) -> str:
    return f'<a href="{e(url)}">{e(text)}</a>'


def alert(job, d, company: dict, cfg: dict, reopened: bool = False) -> tuple[str, str]:
    f = d.facts
    head = " · ".join((["🔁 REOPENED"] if reopened else []) + d.labels)
    referral = cfg["referral_messages"][company["contact"]].format(
        company=company["name"], title=job.title, id=job.id, url=job.url, intro=cfg["profile"]["intro"],
        location=f["location"] or NOT_STATED)

    def row(icon: str, name: str, value: str | None) -> str:
        return f"{icon} {name}: {e(value or NOT_STATED)}"
    lines = [f"<b>{e(head)}</b>", "", f"<b>{e(job.title)}</b>", f"🏢 {e(company['name'])}", f"🆔 Job ID: <code>{e(job.id)}</code>",
             row("📍", "Location", f["location"]), row("⏱", "Duration", f["duration"]), row("📅", "Start", f["start"]),
             row("💰", "Stipend", f["stipend"]), row("🎓", "Eligible batch", f["batch"])]
    if f["problem"]:
        lines.append(f"⚠️ Eligibility: {e(f['problem'])}. Read the posting before you ask.")
    if cfg["roles"][d.role].get("is_internship"):
        lines.append(f"🤝 PPO: “{e(clip(f['ppo'], 500))}”" if f["ppo"] else f"🤝 PPO: {NOT_STATED}")
    lines += [row("⏳", "Deadline", f["deadline"]), f"🔗 {link(job.url, 'Open and apply')}"]
    if "⚠️ LONG" in d.labels:
        lines.append("⚠️ Longer than 3 months: it may clash with college.")
    if company.get("before_applying"):
        lines += ["", f"✋ <b>{e(company['before_applying'])}</b>"]
    lines += ["", "<b>Referral message (tap to copy):</b>", f"<code>{e(referral)}</code>"]
    return f"{head}: {job.title} ({company['name']})", "\n".join(lines)


def _why(rt: dict) -> str:
    return "It is showing a “prove you are human” page, which I don't bypass." if rt.get("blocked") else f"Reason: {rt.get('error', 'unknown')}."


def down(site, rt: dict, since: datetime) -> str:
    lines = [f"❌ <b>I can't check {e(site.name)}</b>",
             f"No successful check since about {since:%-I:%M %p, %d %b}. The other sites are still being checked.", e(_why(rt)),
             f"Look yourself for now: {link(site.url, 'open the job list')}"]
    if rt.get("blocked"):
        lines += ["", f"<b>Turn on the site's own job alerts:</b> {e(site.job_alert_steps)}"]
    return "\n".join(lines + ["", "I keep trying and will tell you when it works again."])


def recovered(site) -> str:
    return f"✅ <b>{e(site.name)}</b> is working again."


def checkin(sites: list, state: dict, runtime: dict, cfg: dict, t: datetime) -> str:
    lines = ["☀️ <b>Daily check-in: your job watcher is alive</b>", "", "<b>Sites</b>"]
    unclear: list[str] = []
    for s in sites:
        rt = runtime.get("sites", {}).get(s.id, {})
        history = [ok for ts, ok in rt.get("history", []) if datetime.fromisoformat(ts) > t - timedelta(hours=24)]
        good, bad = sum(history), len(history) - sum(history)
        last = f"last read {datetime.fromisoformat(rt['last_ok']).astimezone(t.tzinfo):%-I:%M %p, %d %b}" if rt.get("last_ok") else "not read yet"
        icon = "❌" if s.id in state["outages"] else "⚠️" if rt.get("fails") else "✅" if rt.get("last_ok") else "⏳"
        lines.append(f"{icon} {e(s.name)}: {last}" + (f" ({good} checks ok, {bad} failed in 24h)" if history else ""))
        if rt.get("blocked") or s.id in state["outages"]:
            lines.append(f"     {e(_why(rt))} {link(s.url, 'Check it yourself')}")
            if rt.get("blocked"):
                lines.append(f"     Its own alerts: {e(s.job_alert_steps)}")
        if rt.get("cache", {}).get("note"):
            unclear.append(f"• {e(s.name)}: {e(rt['cache']['note'])}. {link(s.url, 'Open')}")
        unclear += [f"• {link(url, title)}: I couldn't open it ({e(err)})" for title, err, url in rt.get("unopened", {}).values()]

    # "Open" = still on the site at the last successful check
    names = {s.id: s.company["name"] for s in sites}
    groups: dict[str, list[str]] = {"alert": [], "checkin": [], "unclear": []}
    for key, r in sorted(state["jobs"].items(), key=lambda kv: kv[1].get("first_seen", ""), reverse=True):
        site_id, job_id = key.split(":", 1)
        if r["decision"] in groups and site_id in names and "gone_since" not in r:
            groups[r["decision"]].append(f"• {e(names[site_id])}: {link(r['url'], r['title'])} ({e(job_id)})"
                                         + (f": {e(r['reason'])}" if r["decision"] == "unclear" else ""))
    place = cfg["defaults"]["location_name"]
    lines += ["", f"<b>Open in {e(place)}, already sent to you: {len(groups['alert'])}</b>"] + groups["alert"][:25]
    if groups["checkin"]:
        lines += ["", f"<b>Open in {e(place)}, non-tech: {len(groups['checkin'])}</b>"] + groups["checkin"][:25]
    unclear += groups["unclear"][:25]
    lines += ["", "<b>Not sure, please look</b>"] + unclear if unclear else ["", "Nothing unclear."]
    checks = [len(runtime.get("sites", {}).get(s.id, {}).get("history", [])) for s in sites if s.checks["every_minutes"] <= 60]
    since = runtime.get("since")
    if checks and max(checks) < 12 and since and datetime.fromisoformat(since) < t - timedelta(hours=24):
        lines += ["", f"⏰ <b>Only {max(checks)} checks in the last day (normally about 24).</b> cron-job.org may have stopped: "
                  "log in there and look at the job, or ask Claude."]
    for r in cfg.get("reminders", []):
        days = (datetime.fromisoformat(r["date"]).date() - t.date()).days
        if days <= 21:
            lines += ["", f"⏰ <b>{e(r['text'])}</b>"]
    return "\n".join(lines + ["", f"<i>No check-in by {cfg['checkin_hour_ist'] + 1} AM tomorrow means something is broken.</i>"])
