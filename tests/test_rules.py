"""The examples you gave, plus the tricky wording around them. If a rule changes, change it here too."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import messages  # noqa: E402
import rules  # noqa: E402
from rules import Job, decide  # noqa: E402

CFG = json.loads((Path(__file__).resolve().parent.parent / "config.json").read_text())
CO = {c["name"]: {**CFG["defaults"], **c} for c in CFG["companies"]}
GARTNER, FIDELITY = CO["Gartner"], CO["Fidelity International"]


def run(company, title, location, text="", **kw):
    return decide(Job(id="X1", title=title, url="https://example.com/x", location=location, text=text, **kw), company, CFG)


class YourExamples(unittest.TestCase):
    def test_gartner_116121_associate_data_analyst(self):
        self.assertEqual(run(GARTNER, "Associate Data Analyst", "Gurgaon", "0-1 years of experience").kind, "skip")

    def test_gartner_115598_sales_internship_barcelona(self):
        self.assertEqual(run(GARTNER, "Sales Internship", "Barcelona", "Join us as an intern", job_type="Intern").kind, "skip")

    def test_fidelity_J71419_analyst_programmer(self):
        self.assertEqual(run(FIDELITY, "Analyst Programmer - Oracle Fusion Cloud Support", "FIL Bengaluru Office", "3 years").kind, "skip")

    def test_fidelity_1454_luxembourg(self):
        d = run(FIDELITY, "Client Relationship Intern", "Luxembourg", "Please note that this is a 6 month full time internship")
        self.assertEqual(d.kind, "skip")

    def test_fidelity_summer_with_graduate_offer(self):
        d = run(FIDELITY, "Technology Summer Internship 2027 - India", "", "Join us. If you do well, a graduate offer will be extended. Bye.")
        self.assertEqual(d.kind, "alert")
        self.assertIn("🔥 INTERNSHIP + PPO", d.labels)
        self.assertIn("☀️ SUMMER", d.labels)
        self.assertEqual(d.facts["ppo"], "If you do well, a graduate offer will be extended.")

    def test_fidelity_trainee_described_as_internship(self):
        d = run(FIDELITY, "Data Management Trainee", "Gurgaon Office", "This is a 10 week internship in our data team.")
        self.assertEqual((d.kind, d.labels), ("alert", ["🎯 INTERNSHIP"]))

    def test_gartner_software_intern(self):
        d = run(GARTNER, "Software Engineering Intern", "Gurgaon", "Build things in Python.")
        self.assertEqual((d.kind, d.labels), ("alert", ["🎯 INTERNSHIP"]))

    def test_gartner_hr_intern(self):
        self.assertEqual(run(GARTNER, "HR Intern", "Gurgaon", "Help the HR team.").kind, "checkin")

    def test_internal_audit(self):
        for co in (GARTNER, FIDELITY):
            self.assertEqual(run(co, "Internal Audit Analyst", "Gurgaon", "International internal audits").kind, "skip")


class WhatCounts(unittest.TestCase):
    def test_full_time_titles_are_skipped(self):
        for t in ("Graduate Engineer", "Associate Software Engineer", "Software Engineer - Fresher", "International Sales Analyst"):
            self.assertEqual(run(FIDELITY, t, "Gurgaon", "A full-time role.").kind, "skip", t)

    def test_job_type_intern_is_enough(self):
        self.assertEqual(run(GARTNER, "Software Engineer, Campus", "Gurgaon", "", job_type="Intern").kind, "alert")

    def test_trainee_only_counts_for_fidelity(self):
        self.assertEqual(run(GARTNER, "Data Trainee", "Gurgaon", "This internship").kind, "skip")

    def test_full_time_trainee_is_not_an_internship(self):
        d = run(FIDELITY, "Technology Trainee", "Gurgaon", "A permanent job. Previous internship experience is a plus.")
        self.assertEqual(d.kind, "unclear")

    def test_fidelity_non_tech_is_alerted_and_marked(self):
        d = run(FIDELITY, "Marketing Intern", "Gurgaon", "Campaigns.")
        self.assertEqual(d.kind, "alert")
        self.assertIn("Non-tech", d.labels)

    def test_vague_title_uses_description(self):
        self.assertEqual(run(GARTNER, "Summer Intern", "Gurgaon", "Code in Python and SQL with our software team.").kind, "alert")
        self.assertEqual(run(GARTNER, "Summer Intern", "Gurgaon", "Help plan our conference.").kind, "checkin")

    def test_running_internships_is_not_an_internship(self):
        self.assertEqual(run(GARTNER, "Internship Program Manager", "Gurgaon").kind, "unclear")
        self.assertEqual(run(GARTNER, "Technical Product Manager Intern", "Gurgaon").kind, "alert")

    def test_unknown_place(self):
        self.assertEqual(run(FIDELITY, "Technology Intern", "", "Our offices include India and China.").kind, "unclear")
        self.assertEqual(run(FIDELITY, "Technology Intern", "", "Our office is in Dalian.").kind, "skip")
        self.assertEqual(run(FIDELITY, "Technology Intern", "Indiana").kind, "skip")


class Facts(unittest.TestCase):
    def labels(self, text, title="Software Intern"):
        return run(GARTNER, title, "Gurgaon", text).labels

    def test_nothing_is_guessed(self):
        d = run(GARTNER, "Software Intern", "Gurgaon", "We have 40 years of experience. You need 6 months of experience and give 2 months notice.")
        self.assertEqual([k for k, v in d.facts.items() if v], ["location"])

    def test_ppo_wording(self):
        for s in ("High performers may receive a PPO.", "You may get a pre-placement offer.", "Possible conversion to full-time.",
                  "Strong interns are converted into permanent employees.", "You could be offered a place on our graduate programme."):
            self.assertIn("🔥 INTERNSHIP + PPO", self.labels(s), s)
        for s in ("This is a full-time internship.", "No PPO is offered.", "This will not lead to a full-time offer.",
                  "This role will not be converted to a permanent position."):
            self.assertNotIn("🔥 INTERNSHIP + PPO", self.labels(s), s)

    def test_long(self):
        for s, long in (("A 6 month full time internship", True), ("Duration:\n6 Months (June to December 2027)", True), ("Duration: 12 weeks", False),
                        ("A 3-month internship", False), ("a 16-week placement", True), ("a one-year internship", True), ("internship of 3 to 6 months", True)):
            self.assertEqual("⚠️ LONG" in self.labels(s), long, s)

    def test_summer(self):
        self.assertIn("☀️ SUMMER", self.labels("", "Summer 2027 Software Intern"))
        self.assertIn("☀️ SUMMER", self.labels("Our internship runs over the summer."))
        for s in ("Enjoy our summer party.", "Interns enjoy our summer party.", "Thank you intern\nSummer is hot"):
            self.assertNotIn("☀️ SUMMER", self.labels(s), s)

    def test_eligibility(self):
        for s, warn in (("Open to MBA students only", True), ("Master's degree students", True), ("Bachelor's or Master's degree", False),
                        ("2027 batch only", True), ("Batch of 2028", False), ("Graduating between 2027 and 2029", False), ("Graduating in 2028 or 2029", False),
                        ("Graduating in 2027 or later", False), ("Final year students", True), ("Pre-final year students", False), ("Founded in 1969", False),
                        ("Graduating by June 2027", True)):
            self.assertEqual("⚠️ CHECK ELIGIBILITY" in self.labels(s), warn, s)

    def test_batch_in_title(self):
        d = run(GARTNER, "Software Internship, Summer 2027 (2028 Graduates)", "Gurgaon", "Master's degree students welcome")
        self.assertIn("2028 Graduates", d.facts["batch"])
        self.assertIn("⚠️ CHECK ELIGIBILITY", run(GARTNER, "Software Internship (2027 Graduates)", "Gurgaon").labels)

    def test_facts_are_found(self):
        f = run(GARTNER, "Software Intern", "Gurgaon", "Duration: 10 weeks\nStart date: May 2027\nA stipend of INR 50,000 per month.\n"
                "Open to the 2028 batch.\nApply by 31 January 2027.").facts
        self.assertEqual((f["duration"], f["start"], f["stipend"]), ("10 weeks", "May 2027", "A stipend of INR 50,000 per month."))
        self.assertEqual((f["batch"], f["deadline"]), ("Open to the 2028 batch.", "31 January 2027"))


class Alerts(unittest.TestCase):
    def test_alert_has_everything(self):
        for company, own in ((GARTNER, "would you be able to refer me"), (FIDELITY, "Don't apply yet. Ask your contact first.")):
            job = Job(id="J9", title="R&D <Software> Intern", url="https://example.com/j?a=1&b=2", location="Gurgaon", text="Hello")
            text = messages.plain(messages.alert(job, decide(job, company, CFG), company, CFG)[1])
            for want in (own, "Job ID: J9", "Stipend: not stated", "Deadline: not stated", "PPO: not stated", CFG["profile"]["intro"], job.title):
                self.assertIn(want, text)
            referral = text.split("Referral message")[1]
            for want in (job.title, "J9", job.url):
                self.assertIn(want, referral)
        self.assertNotIn("Don't apply yet", messages.alert(job, decide(job, GARTNER, CFG), GARTNER, CFG)[1])

    def test_split_long(self):
        parts = messages.split_long("\n".join(["<b>x</b>" * 10] * 200))
        self.assertTrue(len(parts) > 1 and all(len(p) <= 4000 for p in parts))


if __name__ == "__main__":
    unittest.main()
