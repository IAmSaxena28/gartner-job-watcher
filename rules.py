"""What counts as a job worth telling you about, and what the posting actually says.

Everything here is pure text work: no network, no files. Word lists live in config.json.
Rule of the house: if a fact is not in the posting, it is None and is shown as "not stated".
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field


# --------------------------------------------------------------------------- text helpers

def words_re(words: list[str]) -> re.Pattern:
    """Whole-word, case-insensitive match: "intern" matches "Intern" but never "internal"."""
    if not words:
        return re.compile(r"(?!)")           # matches nothing
    alts = "|".join(re.escape(w.lower()) for w in sorted(words, key=len, reverse=True))
    return re.compile(rf"(?<![a-z0-9])(?:{alts})(?![a-z0-9])", re.I)


def html_to_text(s: str) -> str:
    """HTML → text, keeping one line per paragraph / list item / table cell."""
    s = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", s or "")
    s = re.sub(r"(?i)<br\s*/?>|</?(?:p|div|li|ul|ol|h[1-6]|tr|td|table|section|label)\b[^>]*>", "\n", s)
    s = html.unescape(re.sub(r"<[^>]+>", "", s)).replace("\u200b", "")
    lines = (re.sub(r"[ \t\r\f\v\xa0]+", " ", ln).strip() for ln in s.split("\n"))
    return "\n".join(ln for ln in lines if ln)


def sentences(text: str) -> list[str]:
    out = []
    for line in text.split("\n"):
        out += [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9“\"'])", line) if s.strip()]
    return out


def clip(s: str, n: int = 260) -> str:
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def labelled(text: str, label: str) -> str | None:
    """Value of a "Label: value" line, or of a "Label" line followed by the value on the next one."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        m = re.match(rf"(?:{label})\s*(?:[:：–-]\s*|\s+|$)(.*)$", line, re.I)
        if not m:
            continue
        value = m.group(1).strip() or (lines[i + 1].strip() if i + 1 < len(lines) else "")
        if value and len(value) <= 100:
            return value
    return None


# --------------------------------------------------------------------------- facts from the posting

MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
         r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?")
DATE = rf"(?:\d{{1,2}}(?:st|nd|rd|th)?\s+)?{MONTH}\s*(?:\d{{1,2}}(?:st|nd|rd|th)?)?,?\s*20\d\d"
NUMBERS = {w: i for i, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), start=1)}
NUM = r"(\d{1,2}|" + "|".join(NUMBERS) + ")"

DURATION = re.compile(rf"(?<![\w.]){NUM}(?:\s*(?:-|–|—|to)\s*{NUM})?\s*-?\s*(weeks?|months?|years?)\b", re.I)
DURATION_CONTEXT = re.compile(r"\b(intern\w*|program(?:me)?|placement|duration|traineeship|apprenticeship|long)\b", re.I)
DURATION_NOISE = re.compile(r"\b(experience|notice|probation\w*|leave|ago|old|last|past|within|every|over \d+)\b", re.I)

PPO = re.compile(
    r"\bppos?\b|pre-?\s?placement\s+offers?|\bgraduate\s+(?:role\s+|job\s+)?offers?|\breturn\s+offers?"
    r"|\b(?:full[- ]time|permanent)\s+(?:job\s+|role\s+|employment\s+)?(?:offers?|conversion)"
    r"|\boffers?\s+(?:of|for)\s+(?:an?\s+)?(?:full[- ]time|permanent|graduate)"
    r"|\b(?:convert\w*|conversion|transition\w*)\b.{0,60}\b(?:full[- ]time|permanent)"
    r"|\boffered\s+(?:an?\s+)?(?:place|position|role|job)\b.{0,50}\b(?:graduate|full[- ]time|permanent)", re.I)
PPO_NEGATED = re.compile(
    r"\bno\s+(?:ppo|pre-?\s?placement|return|graduate|full[- ]time|permanent|conversion|guarantee\w*\s+conversion)"
    r"|\b(?:not|never|cannot|won['’]t|without)\s+(?:be\s+|lead\s+to\s+|result\s+in\s+|include\s+|offer\s+|convert\w*\s+|"
    r"an?\s+|any\s+|the\s+|possib\w+\s+of\s+)*(?:ppo|pre-?\s?placement|return offer|graduate offer|convert|conversion|"
    r"full[- ]time|permanent)", re.I)

MONEY = re.compile(r"(?:₹|\bINR\b|\bRs\.?|£|€|\$|\bUSD\b|\bGBP\b|\bEUR\b|\bHKD\b)\s?\d[\d,.]*|\d[\d,.]*\s?(?:INR|rupees|LPA|lakhs?)\b", re.I)
PAY_WORDS = re.compile(r"\b(stipend\w*|salary|per month|per annum|monthly|/\s?month|p\.?m\.|remuneration)\b", re.I)

BATCH = re.compile(
    r"\b20\d\d\s*(?:graduates?|batch|pass[- ]?outs?|passing[- ]outs?)\b"
    r"|\b(?:batch|class)\s+of\s+20\d\d|\bgraduat(?:e|es|ing|ion)\b[^.\n]{0,60}\b20\d\d"
    r"|\b(?:pre-?final|penultimate|final|third|3rd|fourth|4th)[- ]year\b", re.I)
POSTGRAD = re.compile(r"\bMBAs?\b|\bpost-?\s?graduat\w*|\bmaster[’']?s\b|\bM\.?\s?Tech\b|\bPh\.?D\b|\bMCA\b|\bPGDM\b", re.I)
UNDERGRAD = re.compile(r"\bbachelor[’']?s?\b|\bunder-?\s?graduat\w*|\bB\.?\s?Tech\b|\bB\.E\.?|\bBE\b|\bBSc\b|\bB\.Sc"
                       r"|\bpre-?final|\bpenultimate|\bany degree|\ball degrees", re.I)

SUMMER = re.compile(
    r"\bsummer\s+(?:20\d\d\s+)?(?:\w+\s+)?(?:intern\w*|program\w*|placement|analyst|associate|trainee)"
    r"|\bintern(?:ship)?s?\s+(?:[\w,'’()-]+ ){0,4}?summer\b(?! (?:party|social|event))|\bsummer\s+(?:of\s+)?20\d\d", re.I)


def _num(s: str | None) -> int | None:
    return None if s is None else int(s) if s.isdigit() else NUMBERS[s.lower()]


def _months(m: re.Match) -> float:
    n = max(_num(m.group(1)), _num(m.group(2)) or 0)
    unit = m.group(3).lower()
    return n / 4.345 if unit.startswith("week") else n * 12 if unit.startswith("year") else n


def find_duration(text: str) -> tuple[str | None, float | None]:
    value = labelled(text, r"(?:internship |programme |program )?duration|(?:internship |programme |program )length")
    if value:
        m = DURATION.search(value)
        return value, _months(m) if m else None
    for s in sentences(text):
        if not DURATION_CONTEXT.search(s):
            continue
        for m in DURATION.finditer(s):
            near = s[max(0, m.start() - 25): m.end() + 25]
            if DURATION_NOISE.search(near) or (m.group(3).lower().startswith("year") and not re.search(
                    r"^\W*(?:long\s+)?(?:\w+\s+)?(?:intern|placement|program)", s[m.end():], re.I)):
                continue
            return m.group(0).strip(), _months(m)
    return None, None


def find_start(text: str) -> str | None:
    value = labelled(text, r"(?:expected |planned |internship |programme )?start(?:ing)?(?: date)?")
    if value and re.search(rf"{MONTH}|20\d\d|immediate", value, re.I):
        return value
    m = re.search(rf"\b(?:start\w*|commenc\w*|begin\w*|join\w*|from)\b[^.\n]{{0,40}}?"
                  rf"((?:between\s+{MONTH}\s+and\s+)?{DATE})", text, re.I)
    return m.group(1).strip() if m else None


def find_stipend(text: str) -> str | None:
    for s in sentences(text):
        if re.search(r"\bstipend", s, re.I) or (MONEY.search(s) and PAY_WORDS.search(s)) or \
                re.search(r"\b(?:un)?paid (?:\w+ )?internship", s, re.I):
            return clip(re.sub(r"(?i)^stipend\s*[:：-]\s*", "", s), 200)
    return None


def find_deadline(text: str) -> str | None:
    value = labelled(text, r"(?:application )?(?:closing date|deadline)|applications? close[sd]?|apply by")
    if value and re.search(r"\d", value):
        return value.rstrip(".")
    for s in sentences(text):
        if re.search(r"\b(?:apply (?:by|before)|deadline|closing date|applications? (?:will )?clos\w+)\b", s, re.I) \
                and re.search(r"\d", s):
            return clip(s, 160)
    return None


def find_ppo(text: str) -> str | None:
    """The exact sentence that promises (or hints at) a job after the internship."""
    for s in sentences(text):
        if PPO.search(s) and not PPO_NEGATED.search(s):
            return s
    return None


def find_batch(text: str) -> str | None:
    hits = [s for s in sentences(text) if BATCH.search(s)]
    return clip(hits[0], 200) if hits else None


def eligibility_problem(text: str, graduation_year: int) -> str | None:
    """Why someone finishing an undergraduate degree in `graduation_year` may not be allowed. None = no problem found."""
    years: set[int] = set()
    for s in sentences(text):
        if not BATCH.search(s):
            continue
        for a, b in re.findall(r"\b(20\d\d)\s*(?:-|–|to|and|or|/)\s*(20\d\d)\b", s):
            years.update(range(int(a), int(b) + 1))
        for m in re.finditer(r"\b(20\d\d)\b", s):
            near = s[max(0, m.start() - 70): m.end() + 25]
            if re.search(r"graduat|batch|class of|pass", near, re.I):
                years.add(int(m.group(1)))
            if re.search(r"\b(?:or later|onwards?|or after|and (?:later|beyond))\b", s[m.end(): m.end() + 20], re.I):
                years.update(range(int(m.group(1)), int(m.group(1)) + 6))
    if years and graduation_year not in years:
        return f"open to {', '.join(map(str, sorted(years)))} graduates, not {graduation_year}"
    if POSTGRAD.search(text) and not UNDERGRAD.search(text):
        return "looks like postgraduate / MBA only"
    if not years and re.search(r"\bfinal[- ]year\b", text, re.I) and not re.search(
            r"\b(?:pre-?final|penultimate|third|3rd|(?:entering|into|before|start\w*)\s+(?:\w+\s+){0,2}final)\b", text, re.I):
        return "asks for final-year students"
    return None


def described_as_internship(text: str) -> bool:
    """True if the description calls this job an internship, ignoring "previous internship experience" wording."""
    text = re.sub(r"(?i)\b(?:previous|prior|past|relevant|any|through|including|completed?)\s+(?:\w+\s+){0,3}internships?\b", " ", text)
    text = re.sub(r"(?i)\binternships?\s+(?:experiences?|or\b|and/or)|\binternships?,", " ", text)
    return bool(re.search(r"\bintern(?:ship)?s?\b", text, re.I))


# --------------------------------------------------------------------------- the decision

@dataclass
class Job:
    """One posting. `in_area` is True/False when the site already filtered by place, None when unknown."""
    id: str
    title: str
    url: str
    location: str = ""
    job_type: str = ""
    in_area: bool | None = None
    text: str | None = None              # full description; None = not opened yet
    deadline: str = ""
    ref: str = ""                        # whatever the site adapter needs to open the posting


@dataclass
class Decision:
    kind: str                            # alert | checkin | unclear | skip
    reason: str = ""
    role: str = ""
    tech: bool = True
    labels: list[str] = field(default_factory=list)
    facts: dict = field(default_factory=dict)


# Someone who runs the internship programme, not an intern ("Product Manager Intern" is still an intern).
RUNS_INTERNSHIPS = re.compile(r"\bintern(?:ship)?s?\s+(?:\w+\s+)?(?:manager|lead|coordinator|recruiter|director|head)\b", re.I)


def match_role(job: Job, company: dict, cfg: dict) -> tuple[str | None, str]:
    """(role name, "yes" | "maybe") for the first role in the company's `watch` list that fits, else (None, "")."""
    for name in company["watch"]:
        role = cfg["roles"][name]
        if words_re(role.get("skip_title_words", [])).search(job.title):
            continue
        if (job.job_type and words_re(role.get("job_types", [])).search(job.job_type)) \
                or words_re(role.get("title_words", [])).search(job.title):
            return name, "yes"
        if company.get("check_maybe_titles") and words_re(role.get("maybe_title_words", [])).search(job.title):
            return name, "maybe"
    return None, ""


def is_tech(title: str, text: str, cfg: dict) -> bool:
    if words_re(cfg["tech_title_words"]).search(title):
        return True
    if words_re(cfg["non_tech_title_words"]).search(title):
        return False
    hits = {m.group(0).lower() for m in words_re(cfg["tech_description_words"]).finditer(text)}
    return len(hits) >= 3                # vague title like "Summer Intern": let the description decide


def in_area(job: Job, company: dict) -> bool | None:
    """Is the job in the area you want? None = the posting does not say, but mentions it somewhere."""
    if job.in_area is not None:
        return job.in_area
    area = words_re(company["location_words"])
    if job.location:
        return bool(area.search(job.location))
    if area.search(job.title):
        return True
    return None if area.search(job.text or "") else False


def decide(job: Job, company: dict, cfg: dict) -> Decision:
    """`job.text` must be filled in. Same input, same answer: this is what the tests pin down."""
    text = job.text or ""
    name, certainty = match_role(job, company, cfg)
    if not name:
        if company.get("check_maybe_titles") and in_area(job, company) and described_as_internship(text):
            return Decision("unclear", "the title doesn't say internship, but the description does")
        return Decision("skip", "not a role you watch")
    role = cfg["roles"][name]
    here = in_area(job, company)
    if here is False:
        return Decision("skip", f"outside {company['location_name']}" + (f" ({job.location})" if job.location else ""), name)
    if certainty == "maybe" and not described_as_internship(text):
        return Decision("unclear", "title looks like a trainee / apprentice role, but the description never calls it an internship", name)
    if here is None:
        return Decision("unclear", f"does not say where it is, but mentions {company['location_name']}", name)
    internship = role.get("is_internship", False)
    if internship and RUNS_INTERNSHIPS.search(job.title):
        return Decision("unclear", "sounds like a job running internships, not an internship", name)

    text = f"{job.title}\n{text}"               # titles carry facts too: "... Summer 2027 (2028 Graduates)"
    duration, months = find_duration(text)
    ppo = find_ppo(text) if internship else None
    problem = eligibility_problem(text, cfg["profile"]["graduation_year"])
    tech = is_tech(job.title, text, cfg)
    labels = [f"🔥 {role['label']} + PPO" if ppo else f"🎯 {role['label']}"]
    if internship and any(SUMMER.search(s) for s in sentences(text)):
        labels.append("☀️ SUMMER")
    if problem:
        labels.append("⚠️ CHECK ELIGIBILITY")
    if internship and months and months > 3.01:
        labels.append("⚠️ LONG")
    if not tech:
        labels.append("Non-tech")
    facts = {"location": job.location or None, "duration": duration, "start": find_start(text),
             "stipend": find_stipend(text), "batch": find_batch(text), "ppo": ppo,
             "deadline": job.deadline or find_deadline(text), "problem": problem}
    if tech or company["non_tech"] == "alert":
        return Decision("alert", "", name, tech, labels, facts)
    if company["non_tech"] == "checkin":
        return Decision("checkin", "non-tech", name, tech, labels, facts)
    return Decision("skip", "non-tech", name, tech, labels, facts)
