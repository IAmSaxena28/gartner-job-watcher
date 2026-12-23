"""How to read each kind of careers site.

The kind is worked out from the link, so adding a company is normally just a name and a link in
config.json. To support a new kind of site: write one small class here and add it to KINDS.

A class needs:
    matches(url)          is this link that kind of site?
    list_jobs(cache)      -> list[Job]. Raise SiteError if the page is not what we expect.
    open_job(job)         fill in job.text (and location / deadline if the page has them)

Manners: we say who we are, keep a gap between requests, obey Retry-After, and if a site shows a
human check we stop and try again much later. We never try to get past one.
"""
from __future__ import annotations

import html
import json
import re
import subprocess
import tempfile
import time
import urllib.parse
from pathlib import Path

from rules import Job, html_to_text, labelled, words_re

USER_AGENT = "job-watcher/2.0 (personal job alerts; checks about once an hour)"
HUMAN_CHECK = re.compile(r"cf-challenge|challenge-platform|security check|just a moment|verify (?:that )?you are (?:a )?human"
                         r"|enable javascript and cookies|captcha", re.I)


class SiteError(Exception):
    """This site could not be read this time. `retry_after` = seconds the site asked us to wait."""
    blocked = False

    def __init__(self, message: str, retry_after: int = 0):
        super().__init__(message)
        self.retry_after = retry_after


class HumanCheck(SiteError):
    """The site showed a "prove you are human" page. We stop here."""
    blocked = True


class Gone(SiteError):
    """HTTP 404 / 410 for one posting."""


# --------------------------------------------------------------------------- http

_last_request: dict[str, float] = {}


def _curl(url: str, payload: dict | None) -> tuple[int, dict, str]:
    with tempfile.TemporaryDirectory() as tmp:
        heads = Path(tmp) / "headers"
        cmd = ["curl", "-sSL", "--compressed", "--max-time", "40", "--proto", "=https", "--proto-redir", "=https",
               "-D", str(heads), "-w", "\n%{http_code}", "-A", USER_AGENT, "-H", "Accept-Language: en"]
        if payload is not None:
            cmd += ["-H", "Accept: application/json", "-H", "Content-Type: application/json", "--data", json.dumps(payload)]
        r = subprocess.run(cmd + ["--", url], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            return 0, {}, r.stderr.strip()
        last = heads.read_text(errors="replace").strip().split("\n\n")[-1].replace("\r", "")
        headers = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in last.split("\n")[1:])}
        body, _, code = r.stdout.rpartition("\n")
        return int(code or 0), headers, body


def fetch(url: str, payload: dict | None = None, gap: float = 10) -> str:
    """One polite request. Waits `gap` seconds since the last request to the same host."""
    host = urllib.parse.urlsplit(url).netloc
    for attempt in (1, 2):
        wait = _last_request.get(host, -1e9) + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        status, headers, body = _curl(url, payload)
        _last_request[host] = time.monotonic()
        if status == 200:
            return body
        if headers.get("cf-mitigated") == "challenge" or (status in (401, 403, 429, 503) and HUMAN_CHECK.search(body)):
            raise HumanCheck(f"the site showed a human-verification page (HTTP {status})")
        asked = headers.get("retry-after", "")
        retry_after = int(asked) if asked.isdigit() else 0
        if status == 429:
            raise SiteError("the site said we are asking too often (HTTP 429)", retry_after)
        if status in (404, 410):
            raise Gone(f"page not found (HTTP {status})")
        if attempt == 1 and (status == 0 or status >= 500) and retry_after <= 60:
            time.sleep(max(20, retry_after))       # a passing hiccup: one more try, then give up until later
            continue
        raise SiteError(f"HTTP {status}" if status else f"no connection ({body[:120]})", retry_after)
    raise AssertionError("unreachable")


def as_json(body: str) -> dict | list:
    try:
        return json.loads(body)
    except ValueError:
        if HUMAN_CHECK.search(body):
            raise HumanCheck("the site showed a human-verification page") from None
        raise SiteError("the site did not answer with job data; its layout may have changed") from None


# --------------------------------------------------------------------------- site kinds

class Site:
    kind = ""
    defaults: dict = {}                      # overrides for config "checks", per kind of site
    listed: int | None = None                # how many jobs the site says it has, if it says
    open_every_job = False                   # True: the list has no location, so each new page is opened once
    job_alert_steps = ("Open the link, sign in or register, and look for \"Job Alerts\" in your account menu. "
                       "Not every company switches this on.")

    def __init__(self, site: dict, company: dict, cfg: dict):
        self.id, self.name, self.url = site["id"], site["name"], site["url"]
        self.company, self.cfg = company, cfg
        self.checks = {**cfg["checks"], **self.defaults, **site.get("checks", {})}
        self.setup()

    def setup(self) -> None: ...

    def get(self, url: str, payload: dict | None = None) -> str:
        return fetch(url, payload, self.checks["seconds_between_requests"])

    def list_jobs(self, cache: dict) -> list[Job]:
        raise NotImplementedError

    def open_job(self, job: Job) -> None: ...

    def internships_worldwide(self) -> list[Job]:
        """Only for --worldwide: proves the reader works when India has nothing."""
        return self.list_jobs({})


class Workday(Site):
    """https://<tenant>.wd<N>.myworkdayjobs.com/<board>"""
    kind = "workday"

    @staticmethod
    def matches(url: str) -> bool:
        return ".myworkdayjobs.com/" in url

    def setup(self) -> None:
        u = urllib.parse.urlsplit(self.url)
        parts = [p for p in u.path.split("/") if p and not re.fullmatch(r"[a-z]{2}-[A-Z]{2}", p)]
        if not parts:
            raise ValueError(f"{self.url}: add the board name at the end, like .../EXT")
        self.base, tenant, board = f"https://{u.netloc}", u.netloc.split(".")[0], parts[0]
        self.api = f"{self.base}/wday/cxs/{tenant}/{board}"
        self.public = f"{self.base}/en-US/{board}"
        self.area = words_re(self.company["location_words"])
        self.type_words = words_re([w for r in self.company["watch"] for w in self.cfg["roles"][r].get("job_types", [])])

    def _page(self, facets: dict, offset: int = 0, search: str = "") -> dict:
        return as_json(self.get(f"{self.api}/jobs", {"appliedFacets": facets, "limit": 20, "offset": offset, "searchText": search}))

    def _all(self, facets: dict, first: dict | None = None, search: str = "", limit: int = 1000) -> list[dict]:
        first = first or self._page(facets, 0, search)
        total, rows = min(first.get("total", 0), limit), list(first.get("jobPostings", []))
        while len(rows) < total:
            more = self._page(facets, len(rows), search).get("jobPostings", [])
            if not more:
                raise SiteError(f"the site listed {total} jobs but only gave {len(rows)}")
            rows += more
        return rows

    @staticmethod
    def _options(data: dict) -> list[tuple[str, str, str]]:
        """Every filter option as (filter name, option text, option id). Some filters are nested."""
        out: list[tuple[str, str, str]] = []

        def walk(facets: list) -> None:
            for f in facets:
                for v in f.get("values", []):
                    if "values" in v:
                        walk([v])
                    else:
                        out.append((f.get("facetParameter", ""), (v.get("descriptor") or "").strip(), v["id"]))
        walk(data.get("facets", []))
        return out

    def _area_filter(self, data: dict) -> dict:
        """City filters beat the country filter: they also catch jobs where India is the second location."""
        options = self._options(data)
        for param in ("locations", "locationCountry"):
            found = {i: text for p, text, i in options if p == param and self.area.search(text)}
            if found:
                print(f"  {self.name}: {self.company['location_name']} means {', '.join(sorted(set(found.values())))}")
                return {param: list(found)}
        return {}

    def _type_filter(self, data: dict) -> dict:
        """The "Intern" job type. It vanishes when no such job is open: that is normal, not an error."""
        ids = [i for p, text, i in self._options(data) if p == "workerSubType" and self.type_words.search(text)]
        return {"workerSubType": ids} if ids else {}

    def _job(self, p: dict, **extra) -> Job:
        path = p["externalPath"]
        fields = [b for b in (p.get("bulletFields") or []) if b]
        tail = path.rsplit("_", 1)[-1]                       # "116121", "J71419-1" (‑1 = reposted)
        job_id = next((f.split()[0] for f in fields if f.split() and
                       (tail == f.split()[0] or tail.startswith(f.split()[0] + "-"))), None)
        return Job(id=job_id or tail or path, title=p["title"], url=self.public + path, ref=path,
                   location=p.get("locationsText") or (fields[0] if len(fields) > 1 and fields[0].split()[0] != job_id else ""),
                   **extra)

    def _find_area(self, cache: dict) -> dict:
        everything = self._page({})
        if not everything.get("total") or not everything.get("facets"):
            raise SiteError("the site returned no jobs at all; its layout may have changed")
        area = self._area_filter(everything)
        cache.pop("note", None)
        if not area:                                         # possible, but worth a look: say so in the check-in
            cache["note"] = f"the site lists no {self.company['location_name']} offices at all right now"
        cache["area"] = area
        return area

    def list_jobs(self, cache: dict) -> list[Job]:
        """Most hours this is ONE request: every extra one is another chance to be shown a human check.
        That one reply has the newest 20 jobs and, in its filters, the number of "Intern" jobs in the whole area.
        Once a day the rest is read too: the older pages, and whether there is a new office."""
        today = time.strftime("%Y-%m-%d", time.gmtime())
        cache["complete"] = False                            # True only when we saw every job in the area
        area = cache.get("area")
        data = self._page(area) if area else None
        if not data or not data.get("total"):
            area = self._find_area(cache)
            if not area:
                cache["complete"] = True
                return []
            data = self._page(area)
        rows, total = list(data.get("jobPostings", [])), data.get("total", 0)
        self.listed = total

        type_filter = self._type_filter(data)
        count = sum(v.get("count", 0) for f in data.get("facets", []) if f.get("facetParameter") == "workerSubType"
                    for v in f.get("values", []) if v["id"] in type_filter.get("workerSubType", []))
        known = cache.get("typed", {})
        if not type_filter:
            cache.pop("typed", None)
            typed = []
        elif known.get("day") == today and known.get("count") == count:
            typed = known["rows"]
        else:
            typed = self._all({**area, **type_filter})
            cache["typed"] = {"day": today, "count": count, "rows": typed}

        if len(rows) >= total:
            cache["complete"] = True
        if cache.get("full_day") != today:
            try:
                if not cache["complete"]:
                    rows = self._all(area, data)
                    cache["complete"] = True
                self._find_area(cache)                       # used from the next check on
                cache["full_day"] = today
            except SiteError as e:                           # we already have what matters; try the rest next time
                print(f"  {self.name}: read the newest {len(rows)} of {total}; the daily full read will be tried again ({e})")
        intern = {r["externalPath"] for r in typed}
        merged = {r["externalPath"]: r for r in typed + rows}
        return [self._job(r, in_area=True, job_type="Intern" if p in intern else "") for p, r in merged.items()]

    def open_job(self, job: Job) -> None:
        info = as_json(self.get(self.api + job.ref)).get("jobPostingInfo") or {}
        if not info:
            raise SiteError("the job page was empty")
        job.text = html_to_text(info.get("jobDescription", ""))
        places = [info.get("location")] + list(info.get("additionalLocations") or [])
        job.location = "; ".join(dict.fromkeys(p for p in places if p)) or job.location
        job.url = info.get("externalUrl") or job.url
        job.deadline = info.get("jobPostingEndDateAsText") or info.get("timeLeftToApply") or info.get("endDate") or ""

    def internships_worldwide(self) -> list[Job]:
        everything = self._page({})
        type_filter = self._type_filter(everything)
        rows = {r["externalPath"]: (r, "Intern") for r in (self._all(type_filter) if type_filter else [])}
        for r in self._all({}, search="internship", limit=20):
            rows.setdefault(r["externalPath"], (r, ""))
        return [self._job(r, job_type=t) for r, t in rows.values()]


class TalNet(Site):
    """https://<company>.tal.net job boards: plain web pages. robots.txt asks for 10 seconds between requests."""
    kind = "tal.net"
    defaults = {"every_minutes": 360, "retry_after_failure_minutes": 60, "seconds_between_requests": 10.5}
    open_every_job = True
    job_alert_steps = ("Open the link, scroll to the bottom of the job list, tap \"Programme/Event Alerts\", "
                       "register or log in, choose India and save.")

    @staticmethod
    def matches(url: str) -> bool:
        return ".tal.net/" in url

    def list_jobs(self, cache: dict) -> list[Job]:
        page = self.get(self.url)
        jobs: dict[str, Job] = {}                            # each vacancy is on the page twice: keep one per id
        for m in re.finditer(r'<a\b[^>]*href="([^"]*/opp/(\d+)[^"]*)"[^>]*>(.*?)</a>', page, re.S):
            title = html_to_text(m.group(3)).replace("\n", " ")
            if title:
                jobs.setdefault(m.group(2), Job(id=m.group(2), title=title, url=urllib.parse.urljoin(self.url, m.group(1))))
        said = re.search(r"(\d+)\s+results?\s+match", page, re.I)
        if not jobs and not (said and said.group(1) == "0") and not re.search(r"\bno (?:results|vacancies|opportunities)", page, re.I):
            if HUMAN_CHECK.search(page):
                raise HumanCheck("the site showed a human-verification page")
            raise SiteError("no job list on the page; its layout may have changed")
        if said and int(said.group(1)) > len(jobs):
            cache["note"] = f"the site says {said.group(1)} vacancies but the page shows {len(jobs)}: open the link to see the rest"
        else:
            cache.pop("note", None)
        return list(jobs.values())

    def open_job(self, job: Job) -> None:
        page = self.get(job.url)
        start = re.search(r"<h1\b", page)
        if not start:
            if HUMAN_CHECK.search(page):
                raise HumanCheck("the site showed a human-verification page")
            raise SiteError("the vacancy page looks different from usual")
        job.text = html_to_text(page[start.start():])
        job.location = labelled(job.text, r"(?:work |job |office )?locations?") or ""
        programme = re.search(r"\nProgramme\n([^\n]{1,60})", job.text)      # the site's own type: "Internship", "Graduate"...
        job.job_type = programme.group(1) if programme else ""


# The four below are official public job feeds, made for programs to read.

class Greenhouse(Site):
    """https://boards.greenhouse.io/<company> or https://job-boards.greenhouse.io/<company>"""
    kind = "greenhouse"

    @staticmethod
    def matches(url: str) -> bool:
        return "greenhouse.io/" in url

    def list_jobs(self, cache: dict) -> list[Job]:
        board = urllib.parse.urlsplit(self.url).path.strip("/").split("/")[0]
        data = as_json(self.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"))
        return [Job(id=str(j["id"]), title=j["title"], url=j["absolute_url"], location=(j.get("location") or {}).get("name", ""),
                    text=html_to_text(html.unescape(j.get("content", ""))),    # the feed escapes its HTML once
                    deadline=j.get("application_deadline") or "") for j in data["jobs"]]


class Lever(Site):
    """https://jobs.lever.co/<company>"""
    kind = "lever"

    @staticmethod
    def matches(url: str) -> bool:
        return "jobs.lever.co/" in url or "jobs.eu.lever.co/" in url

    def list_jobs(self, cache: dict) -> list[Job]:
        u = urllib.parse.urlsplit(self.url)
        api = "https://api.eu.lever.co" if ".eu." in u.netloc else "https://api.lever.co"
        out = []
        for j in as_json(self.get(f"{api}/v0/postings/{u.path.strip('/').split('/')[0]}?mode=json")):
            c = j.get("categories") or {}
            text = "\n".join([j.get("descriptionPlain") or ""] +
                             [html_to_text(f"<p>{x.get('text', '')}</p>{x.get('content', '')}") for x in j.get("lists") or []] +
                             [j.get("additionalPlain") or ""])
            out.append(Job(id=j["id"], title=j["text"], url=j["hostedUrl"], job_type=c.get("commitment") or "",
                           location="; ".join(c.get("allLocations") or [c.get("location") or ""]), text=text))
        return out


class Ashby(Site):
    """https://jobs.ashbyhq.com/<company>"""
    kind = "ashby"

    @staticmethod
    def matches(url: str) -> bool:
        return "jobs.ashbyhq.com/" in url

    def list_jobs(self, cache: dict) -> list[Job]:
        board = urllib.parse.urlsplit(self.url).path.strip("/").split("/")[0]
        data = as_json(self.get(f"https://api.ashbyhq.com/posting-api/job-board/{board}"))
        return [Job(id=j["id"], title=j["title"], url=j["jobUrl"], job_type=j.get("employmentType") or "",
                    location="; ".join([j.get("location") or ""] + [s.get("location", "") for s in j.get("secondaryLocations") or []]),
                    text=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", ""))) for j in data["jobs"]]


class SmartRecruiters(Site):
    """https://jobs.smartrecruiters.com/<Company> or https://careers.smartrecruiters.com/<Company>"""
    kind = "smartrecruiters"

    @staticmethod
    def matches(url: str) -> bool:
        return "smartrecruiters.com/" in url

    def setup(self) -> None:
        company = urllib.parse.urlsplit(self.url).path.strip("/").split("/")[0]
        self.api, self.public = f"https://api.smartrecruiters.com/v1/companies/{company}/postings", f"https://jobs.smartrecruiters.com/{company}"

    def list_jobs(self, cache: dict) -> list[Job]:
        rows, total = [], 1
        while len(rows) < total:
            data = as_json(self.get(f"{self.api}?limit=100&offset={len(rows)}"))
            total = data.get("totalFound", 0)
            if not data.get("content"):
                break
            rows += data["content"]
        out = []
        for j in rows:
            loc = j.get("location") or {}
            place = loc.get("fullLocation") or ", ".join(x for x in (loc.get("city"), loc.get("region")) if x)
            if (loc.get("country") or "").lower() == "in" and "india" not in place.lower():
                place += ", India"
            out.append(Job(id=j["id"], title=j["name"], url=f"{self.public}/{j['id']}", ref=j["id"], location=place,
                           job_type=(j.get("typeOfEmployment") or {}).get("label") or ""))
        return out

    def open_job(self, job: Job) -> None:
        data = as_json(self.get(f"{self.api}/{job.ref}"))
        sections = (data.get("jobAd") or {}).get("sections") or {}
        job.text = "\n".join(html_to_text(s.get("text", "")) for s in sections.values() if isinstance(s, dict))


KINDS = [Workday, TalNet, Greenhouse, Lever, Ashby, SmartRecruiters]


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def load_sites(cfg: dict) -> list[Site]:
    """Turn config.json into site readers, filling in defaults and refusing anything that is clearly a mistake."""
    sites: list[Site] = []
    for entry in cfg["companies"]:
        company = {**cfg["defaults"], **entry}
        for role in company["watch"]:
            if role not in cfg["roles"]:
                raise ValueError(f"{company['name']}: \"watch\" names an unknown role: {role}")
        if company["contact"] not in cfg["referral_messages"]:
            raise ValueError(f"{company['name']}: unknown \"contact\": {company['contact']}")
        for i, raw in enumerate(company["sites"]):
            site = {"url": raw} if isinstance(raw, str) else dict(raw)
            kind = next((k for k in KINDS if k.matches(site["url"])), None)
            if not kind:
                raise ValueError(f"{company['name']}: don't know how to read {site['url']} yet; add a class to sites.py")
            site.setdefault("id", slug(company["name"]) + (f"-{slug(kind.kind)}-{i + 1}" if i else ""))
            site.setdefault("name", company["name"] + (f" ({kind.kind})" if i else ""))
            sites.append(kind(site, company, cfg))
    ids = [s.id for s in sites]
    if len(set(ids)) != len(ids):
        raise ValueError(f"two sites share an id in config.json: {ids}")
    return sites
