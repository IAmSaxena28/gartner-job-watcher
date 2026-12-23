# Job Watcher

Watches careers sites and sends a Telegram alert when an internship opens in India.
Right now it watches **Gartner** and **Fidelity International** (main site and early careers site).

Each alert shows the facts from the posting (with "not stated" when something is missing) and a
referral message ready to copy.

## Add another company or role

Easiest: open this repo in Claude Code and say, for example, *"also watch Acme, here is their careers link"*
or *"also watch data analyst roles at Gartner"*. `CLAUDE.md` tells Claude exactly what to do.

By hand, for a company:

```bash
python3 scraper.py --add "Company name" https://link-to-its-job-list
python3 scraper.py --dry-run --worldwide --only company-name
```

Then commit and push `config.json`. These kinds of link work without any new code:

| Kind of site | The link looks like |
|---|---|
| Workday | `https://company.wd5.myworkdayjobs.com/Board` |
| tal.net | `https://company.tal.net/.../jobboard/...` |
| Greenhouse | `https://boards.greenhouse.io/company` |
| Lever | `https://jobs.lever.co/company` |
| Ashby | `https://jobs.ashbyhq.com/company` |
| SmartRecruiters | `https://jobs.smartrecruiters.com/Company` |

Anything else needs one small class in `sites.py`.

## What it alerts on

- **India only.**
- **Internships only.** The site's job type says Intern, or the title has *intern*, *interns* or
  *internship* as a whole word (*internal* and *international* don't count). For Fidelity, *trainee*,
  *apprentice* and *summer programme* titles also count if the description calls the job an internship.
- **Gartner:** tech internships are alerted. Non-tech ones are listed in the daily check-in.
- **Fidelity:** every India internship is alerted. Non-tech ones are marked "Non-tech".
- Full-time jobs are skipped, including fresher, associate and graduate roles.

| Label | Meaning |
|---|---|
| 🔥 INTERNSHIP + PPO | The posting mentions a PPO, graduate offer or conversion to full-time. The exact sentence is quoted |
| 🎯 INTERNSHIP | No PPO mentioned |
| ☀️ SUMMER | Summer internship |
| ⚠️ CHECK ELIGIBILITY | Looks postgraduate only, final-year only, or not open to 2028 graduates |
| ⚠️ LONG | Longer than 3 months |

Each job alerts once. If it disappears for more than 3 days and comes back, it alerts again as 🔁 REOPENED.

## How do I know it's working?

At about **8 AM IST** you get a **☀️ Daily check-in**: the status of each site, open India internships, and
anything unclear. **If it hasn't arrived by 9 AM, something is broken.**

- **❌** arrives only after about 3 hours without a successful check, and names the site. Other sites carry on.
- **✅** arrives only if a ❌ was sent before it.
- A green tick on GitHub means the watcher ran. A site that failed in that run shows as a yellow warning.

## How often it checks

cron-job.org starts the workflow every 15 minutes. The code ends early unless a site is due:

| Site | Checked | Requests per check |
|---|---|---|
| Workday sites | about once an hour | usually 1. Once a day it reads everything, ten seconds apart |
| tal.net sites | 4 times a day (`robots.txt` asks for 10 seconds between requests) | 1, plus 1 for each new vacancy |

**Why it is this gentle:** the old version failed about 1 run in 4. Every failure checked was HTTP 429 from Workday,
and that 429 page is a Cloudflare "prove you are human" check, not a normal "slow down" reply. It appears at random:
a run was equally likely to fail after a good run or a bad one. The old code then retried 4 times in 30 seconds, which
never helped, and sent a ❌ and a commit every time. The watcher now says what it is, stops at the first human check,
and tries again 30 minutes later. Expect some failed checks every day; they are normal and silent. It never tries to
get past a human check.

If a site keeps showing the check, the ❌ message and the daily check-in give you its link and the steps to switch on
the site's own job alerts.

## Settings (`config.json`)

- `profile`: your intro for referral messages, and your graduation year.
- `defaults`: used by every company unless the company sets its own value.
  - `non_tech`: `alert`, `checkin` or `skip`
  - `contact`: which message in `referral_messages` to use
  - `location_name` and `location_words`: where to look
- `companies`: who to watch. `roles`: what to watch for.
- `checks`: how often, and how long before a ❌.
- `reminders`: dated notes that appear in the check-in 3 weeks before the date.

Don't change a site's `id`: it is how already-sent jobs are remembered.

## Files

| File | Job |
|---|---|
| `scraper.py` | Timing, sending and memory. Run this one |
| `sites.py` | Reads each kind of careers site |
| `rules.py` | Decides what counts and picks out facts |
| `messages.py` | Wording of every message |
| `seen_jobs.json` | Memory of jobs already dealt with. Saved right after each alert |
| `runtime.json` | When each site was last checked. Kept in GitHub's cache, never committed |

## Commands

| Command | What it does |
|---|---|
| `python3 scraper.py` | Normal run: checks the sites that are due |
| `python3 scraper.py --dry-run` | Checks every site, prints the result, sends and saves nothing |
| `python3 scraper.py --dry-run --worldwide` | Lists internships everywhere, to prove the readers work |
| `python3 scraper.py --sample-alert` | Sends one made-up alert marked TEST |
| `python3 scraper.py --test-alert` | Sends a "connected" message |
| `python3 -m unittest discover -s tests` | Runs the tests |

On GitHub: **Actions → Check jobs → Run workflow**, then pick what to do.

## Setup from scratch

1. In Telegram, message **@BotFather**, send `/newbot`, and copy the token. Open your new bot and press **Start**.
2. `cp .env.example .env`, paste the token into `TELEGRAM_BOT_TOKEN`, run
   `python3 scraper.py --telegram-chat-id`, and copy the number into `TELEGRAM_CHAT_ID`.
3. On GitHub: **Settings → Secrets and variables → Actions**. Add both values as secrets.
4. cron-job.org calls GitHub's API to start `check-jobs.yml` on `main` every 15 minutes, using a key that can only
   start Actions in this repo. **The key expires on 2027-11-17.** Before then, make a new one and paste it into the
   cron-job.org job's `Authorization` header. The daily check-in will remind you.

To pause alerts, switch the job off on cron-job.org and disable the workflow in the Actions tab.

Email (`SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_TO`) and WhatsApp through CallMeBot (`CALLMEBOT_PHONE`,
`CALLMEBOT_APIKEY`) also work if you add those secrets.
