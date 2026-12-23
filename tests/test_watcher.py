"""Reading each kind of site, timing, ❌/✅ messages, and never sending the same job twice. No network."""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scraper  # noqa: E402
import sites  # noqa: E402
from rules import Job  # noqa: E402

CFG = json.loads((Path(__file__).resolve().parent.parent / "config.json").read_text())
GARTNER, FIDELITY, EARLY = sites.load_sites(CFG)
T0 = datetime(2027, 1, 10, 12, 0, tzinfo=timezone.utc)

FIL_ROW = {"title": "Analyst Programmer - Oracle Fusion Cloud Support", "externalPath": "/job/FIL-Bengaluru-Office/Analyst-Programmer_J71419-1",
           "bulletFields": ["FIL Bengaluru Office", "J71419 Analyst Programmer - Oracle Fusion Cloud Support (Open)", "Posting Date: 23/12/2026"]}
GARTNER_ROW = {"title": "Associate Data Analyst", "externalPath": "/job/Gurgaon/Associate-Data-Analyst_116121",
               "locationsText": "Gurgaon", "bulletFields": ["116121"]}


def facets(intern=False):
    f = [{"facetParameter": "locationMainGroup", "values": [
        {"facetParameter": "locations", "values": [{"descriptor": "Gurgaon", "id": "ggn"}, {"descriptor": "Barcelona", "id": "bcn"}]}]}]
    return f + [{"facetParameter": "workerSubType", "values": [{"descriptor": "Regular", "id": "reg"}] +
                 ([{"descriptor": "Intern", "id": "int"}] if intern else [])}]


class Readers(unittest.TestCase):
    def test_job_ids(self):
        self.assertEqual(FIDELITY._job(FIL_ROW).id, "J71419")
        self.assertEqual(FIDELITY._job(FIL_ROW).location, "FIL Bengaluru Office")
        self.assertEqual(GARTNER._job(GARTNER_ROW).id, "116121")

    def workday(self, total=45, interns=0, block_after=None, cache=None, checks=1):
        """Pretend Workday with `total` India jobs. Every request after `block_after` meets a human check."""
        calls, cache = [], {} if cache is None else cache

        def row(i):
            return {"title": f"Job {i}", "externalPath": f"/job/Gurgaon/Job_{i}", "locationsText": "Gurgaon", "bulletFields": [str(i)]}

        def fake(url, payload=None, gap=0):
            if block_after is not None and len(calls) >= block_after:
                raise sites.HumanCheck("human check")
            f, off = payload["appliedFacets"], payload["offset"]
            calls.append((f, off))
            ids = range(total - interns, total) if "workerSubType" in f else range(total)     # interns are the oldest jobs
            fs = facets(interns > 0)
            fs[1]["values"][-1]["count"] = interns
            return json.dumps({"total": len(ids), "facets": fs, "jobPostings": [row(i) for i in ids[off:off + 20]]})
        with mock.patch.object(sites, "fetch", fake), mock.patch("builtins.print"):
            for _ in range(checks):
                jobs = GARTNER.list_jobs(cache)
        return jobs, calls, cache

    def test_workday_daily_full_read_then_one_request(self):
        jobs, _, cache = self.workday()
        self.assertEqual((len(jobs), cache["complete"], jobs[0].in_area, cache["area"]), (45, True, True, {"locations": ["ggn"]}))
        jobs, calls, cache = self.workday(cache=cache)
        self.assertEqual((len(jobs), len(calls), cache["complete"]), (20, 1, False))

    def test_workday_no_intern_filter_is_fine(self):
        self.assertEqual({j.job_type for j in self.workday()[0]}, {""})

    def test_workday_old_intern_job_is_found_from_page_one(self):
        _, _, cache = self.workday()
        jobs, calls, cache = self.workday(interns=1, cache=cache)
        self.assertEqual(([j.id for j in jobs if j.job_type], len(calls)), (["44"], 2))
        jobs, calls, _ = self.workday(interns=1, cache=cache)                                  # already known: one request again
        self.assertEqual(([j.id for j in jobs if j.job_type], len(calls)), (["44"], 1))

    def test_workday_block_halfway_keeps_what_was_read(self):
        jobs, _, cache = self.workday(block_after=2)
        self.assertEqual((len(jobs), cache["complete"], "full_day" in cache), (20, False, False))
        jobs, _, cache = self.workday(cache=cache)                                             # next hour finishes the job
        self.assertEqual((len(jobs), cache["complete"], "full_day" in cache), (45, True, True))
        with self.assertRaises(sites.HumanCheck):
            self.workday(block_after=0, cache=cache)

    def test_early_careers_list(self):
        link = '<a class="subject" href="https://fidelityinternational.tal.net/x/opp/{0}-A/en-GB">\n {1} </a>'
        page = "<h2>2 results match!</h2>" + (link.format(1454, "Client Relationship Intern") + link.format(1456, "R&amp;D Student")) * 2
        with mock.patch.object(sites, "fetch", lambda *a: page):
            self.assertEqual([(j.id, j.title) for j in EARLY.list_jobs({})], [("1454", "Client Relationship Intern"), ("1456", "R&D Student")])
        detail = ('<nav>India</nav><h1 class="section">Client Relationship Intern</h1><p><strong><span>Location &#160; </span></strong>Luxembourg</p>'
                  '<div>Programme</div><div>Internship</div>')
        job = Job("1454", "Client Relationship Intern", "https://x.tal.net/")
        with mock.patch.object(sites, "fetch", lambda *a: detail):
            EARLY.open_job(job)
        self.assertEqual((job.location, job.job_type), ("Luxembourg", "Internship"))

    def test_early_careers_problems(self):
        for page, err in (("Security Check. Enable JavaScript and cookies to continue", sites.HumanCheck), ("<h1>New look!</h1>", sites.SiteError)):
            with mock.patch.object(sites, "fetch", lambda *a, p=page: p), self.assertRaises(err):
                EARLY.list_jobs({})
        with mock.patch.object(sites, "fetch", lambda *a: "0 results match!"):
            self.assertEqual(EARLY.list_jobs({}), [])

    def test_human_check_and_retry_after(self):
        for reply, err, wait in (((429, {"cf-mitigated": "challenge"}, ""), sites.HumanCheck, 0), ((429, {"retry-after": "7200"}, "slow"), sites.SiteError, 7200)):
            with mock.patch.object(sites, "_curl", return_value=reply) as curl, self.assertRaises(err) as got:
                sites.fetch("https://a.example/x", gap=0)
            self.assertEqual((curl.call_count, got.exception.retry_after), (1, wait))              # asked once, no hammering

    def test_other_kinds_are_recognised(self):
        for url, kind in (("https://boards.greenhouse.io/acme", "greenhouse"), ("https://jobs.lever.co/acme", "lever"),
                          ("https://jobs.ashbyhq.com/acme", "ashby"), ("https://jobs.smartrecruiters.com/Acme", "smartrecruiters")):
            cfg = {**CFG, "companies": CFG["companies"] + [{"name": "Acme", "sites": [url]}]}
            self.assertEqual((sites.load_sites(cfg)[-1].kind, sites.load_sites(cfg)[-1].id), (kind, "acme"))

    def test_add_company(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps(CFG))
            with mock.patch.object(scraper, "CONFIG_FILE", path), mock.patch("builtins.print"):
                scraper.add_company("Acme", "https://acme.wd1.myworkdayjobs.com/en-US/Careers")
                self.assertEqual(sites.load_sites(json.loads(path.read_text()))[-1].api, "https://acme.wd1.myworkdayjobs.com/wday/cxs/acme/Careers")
                with self.assertRaises(SystemExit):
                    scraper.add_company("Nope", "https://careers.example.com")
                self.assertEqual(len(json.loads(path.read_text())["companies"]), len(CFG["companies"]) + 1)


class Behaviour(unittest.TestCase):
    """A pretend internet, clock and Telegram."""

    def setUp(self):
        self.t, self.sent, self.pushes, self.telegram_ok = T0, [], 0, True
        self.jobs = {s.id: [] for s in (GARTNER, FIDELITY, EARLY)}
        self.broken: dict = {}
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / "seen.json"
        self.runtime: dict = {}
        self.write({"version": 2, "last_checkin": "2027-01-10"})

        def listing(site, cache):
            if site.id in self.broken:
                raise self.broken[site.id]
            return [Job(**{"text": "", "in_area": True, **j}) for j in self.jobs[site.id]]

        def send(subject, rich, dry=False):
            if self.telegram_ok:
                self.sent.append((subject, rich))
            return self.telegram_ok

        def push():
            self.pushes += 1
            return True
        for p in (mock.patch.object(sites.Workday, "list_jobs", listing), mock.patch.object(sites.TalNet, "list_jobs", listing),
                  mock.patch.object(scraper, "notify", send), mock.patch.object(scraper, "push_state", push),
                  mock.patch.object(scraper, "STATE_FILE", self.file), mock.patch.object(scraper, "now", lambda: self.t),
                  mock.patch("builtins.print")):
            p.start()
            self.addCleanup(p.stop)

    def write(self, state):
        self.file.write_text(json.dumps(state))

    def trigger(self, minutes=15):
        self.t += timedelta(minutes=minutes)
        w = scraper.Watcher(CFG, scraper.read_json(self.file), self.runtime)
        w.run([GARTNER, FIDELITY, EARLY])
        return w

    def subjects(self):
        return [s for s, _ in self.sent]

    def intern(self, **kw):
        return {"id": "1", "title": "Software Intern", "url": "https://example.com/1", "location": "Gurgaon", **kw}

    def test_hourly_and_six_hourly(self):
        for _ in range(96):                                      # 24 hours of 15-minute triggers
            self.trigger()
        done = {i: len(self.runtime["sites"][i]["history"]) for i in self.jobs}
        self.assertEqual(done, {"gartner": 24, "fidelity": 24, "fidelity-early-careers": 4})

    def test_alert_once_and_saved_at_once(self):
        self.jobs["gartner"] = [self.intern(), self.intern(id="2", title="Data Intern")]
        saved_when = []
        with mock.patch.object(scraper, "push_state", lambda: saved_when.append((len(self.sent), len(json.loads(self.file.read_text())["jobs"])))):
            self.trigger()
        self.assertEqual(saved_when, [(1, 1), (2, 2)])           # pushed after each alert, before the next one
        self.trigger(60)
        self.assertEqual(len(self.sent), 2)

    def test_undelivered_alert_is_tried_again(self):
        self.jobs["gartner"], self.telegram_ok = [self.intern()], False
        self.assertEqual(self.trigger().undelivered, 1)
        self.telegram_ok = True
        self.trigger(60)
        self.assertEqual(len(self.sent), 1)

    def test_same_id_at_two_companies(self):
        self.jobs["gartner"] = self.jobs["fidelity"] = [self.intern()]
        self.trigger()
        self.assertEqual(len(self.sent), 2)

    def test_short_failure_is_silent_and_not_committed(self):
        self.trigger()
        pushes = self.pushes
        self.broken["gartner"] = sites.HumanCheck("human check")
        for _ in range(8):                                       # about an hour of failing after it became due
            self.trigger()
        self.assertGreaterEqual(self.runtime["sites"]["gartner"]["fails"], 2)
        self.broken.clear()
        for _ in range(8):
            self.trigger()
        self.assertEqual((self.sent, self.pushes), ([], pushes))

    def test_long_failure_names_the_site_once_and_others_continue(self):
        self.trigger()
        start = self.t
        self.broken["gartner"] = sites.HumanCheck("human check")
        self.jobs["fidelity"] = [self.intern()]
        when = None
        for _ in range(40):
            self.trigger()
            if when is None and any(s.startswith("❌") for s in self.subjects()):
                when = self.t - start
        self.assertTrue(timedelta(hours=2, minutes=45) <= when <= timedelta(hours=3, minutes=30), when)
        bad = [x for x in self.sent if x[0].startswith("❌")]
        self.assertEqual(len(bad), 1)
        self.assertIn("Gartner", bad[0][0])
        self.assertIn("job alerts", bad[0][1])
        self.assertTrue(any("Software Intern" in s for s in self.subjects()))
        self.broken.clear()
        for _ in range(8):
            self.trigger()
        self.assertEqual(sum(s.startswith("✅") for s in self.subjects()), 1)

    def test_six_hourly_site_does_not_alarm_on_first_failure(self):
        self.trigger()
        self.broken["fidelity-early-careers"] = sites.SiteError("HTTP 500")
        for _ in range(24 + 6):                                  # due after 6 h, then 1.5 h of failing
            self.trigger()
        self.assertEqual(self.sent, [])
        for _ in range(8):
            self.trigger()
        self.assertEqual(len(self.sent), 1)

    def test_outage_does_not_make_old_jobs_new(self):
        self.jobs["gartner"] = [self.intern()]
        self.trigger()
        self.broken["gartner"] = sites.SiteError("x")
        self.trigger(60 * 24 * 6)
        self.broken.clear()
        self.trigger(60 * 24)
        self.assertEqual(sum("Software Intern" in s for s in self.subjects()), 1)

    def test_partial_list_does_not_mean_gone(self):
        self.jobs["gartner"] = [self.intern()]
        self.trigger()
        self.jobs["gartner"] = []
        self.runtime["sites"]["gartner"]["cache"]["complete"] = False
        self.trigger(60)
        self.assertNotIn("gone_since", json.loads(self.file.read_text())["jobs"]["gartner:1"])

    def test_checkin_says_if_the_timer_stopped(self):
        for _ in range(8):
            self.trigger(60 * 6)
        self.assertTrue(any("cron-job.org may have stopped" in r for s, r in self.sent if "check-in" in s))

    def test_reopened(self):
        self.jobs["gartner"] = [self.intern()]
        self.trigger()
        self.jobs["gartner"] = []
        self.trigger(60)
        self.jobs["gartner"] = [self.intern()]
        self.trigger(60 * 24 * 5)
        self.assertTrue(any("REOPENED" in s for s in self.subjects()))

    def test_old_memory_is_converted(self):
        self.write({"failures": 0, "last_heartbeat": "2027-01-10", "jobs": {
            "1": {"decision": "match", "title": "Software Intern", "first_seen": "2027-01-01", "last_seen": "2027-01-10"},
            "116121": {"decision": "match", "title": "Associate Data Analyst", "first_seen": "2026-11-22", "last_seen": "2027-01-10"}}})
        self.jobs["gartner"] = [self.intern(), self.intern(id="116121", title="Associate Data Analyst")]
        self.trigger()
        state = json.loads(self.file.read_text())
        self.assertEqual((self.sent, sorted(state["jobs"]), state["version"]), ([], ["gartner:1", "gartner:116121"], 2))

    def test_one_bug_does_not_stop_the_rest(self):
        self.broken["gartner"] = KeyError("surprise")
        self.jobs["fidelity"] = [self.intern()]
        self.trigger()
        self.assertEqual(len(self.sent), 1)

    def test_daily_checkin(self):
        self.jobs["gartner"] = [self.intern(id="7", title="HR Intern")]
        self.broken["fidelity-early-careers"] = sites.HumanCheck("human check")
        for _ in range(96):
            self.trigger()
        checkins = [r for s, r in self.sent if "check-in" in s]
        self.assertEqual(len(checkins), 1)
        for want in ("HR Intern", "non-tech: 1", EARLY.url, "Programme/Event Alerts"):
            self.assertIn(want, checkins[0])


if __name__ == "__main__":
    unittest.main()
