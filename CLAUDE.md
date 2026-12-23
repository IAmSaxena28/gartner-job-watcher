# Job watcher: notes for Claude

Personal job watcher. Runs on GitHub Actions, sends Telegram alerts. The owner is a student, not a developer: do the
work end to end, don't ask technical questions, explain in plain words. Standard library Python only, plus `curl`.

## "Also watch <company>"

1. Find the company's real job list (follow "Apply" on its careers page and look at the link). Kinds that need no code
   are listed in README.md.
2. `python3 scraper.py --add "Company" <link>`
3. In the new `config.json` entry set only what differs from `defaults`:
   - has a referral contact there: `"contact": "friend"`, `"non_tech": "alert"`, `"before_applying": "Don't apply yet. Ask your contact first."`
   - trainee / apprentice titles may be internships there: `"check_maybe_titles": true`
   - other city or country: `"location_name"` and `"location_words"`
   - which roles: `"watch": ["internship", "<role>"]`
4. `python3 scraper.py --dry-run --worldwide --only <id>`, then the same without `--worldwide`. Check that IDs, titles and
   locations look right, not just that it ran.
5. Run the tests, commit, push, then dry-run on GitHub, because sites can treat GitHub differently from this Mac:
   `gh workflow run check-jobs.yml -f mode=dry-run-worldwide -f only=<id>`
6. Tell the owner how many alerts the first real run will send.

A kind of site we can't read yet: add one class to `sites.py`, add it to `KINDS`, and add a test with a small sample of
its reply. Prefer an official feed or API. Read its robots.txt and follow it.

## "Also watch <role>"

Add it to `roles` in `config.json` and to `watch` for the companies that want it (or in `defaults` for all):

    "data_analyst": {
      "label": "DATA ANALYST",
      "title_words": ["data analyst"],
      "skip_title_words": ["senior", "lead", "manager", "principal", "director"]
    }

- `title_words` match whole words. `job_types` matches the site's own job type. `maybe_title_words` count only if the
  description calls the job an internship.
- `"is_internship": true` switches on the PPO, SUMMER and LONG labels.
- Order in `watch` matters: the first role that fits wins.
- The profile intro says "looking for an internship". For a full-time role, ask what it should say.
- Add a test to `tests/test_rules.py` with one title that should match and one that should not.

## Rules that must stay true

- Never get around a human check, rate limit or robots.txt: no proxies, no fake browser identity, no quick retries.
- Never guess a fact. Missing means "not stated".
- Save right after each alert. Never rename a site `id` or `check-jobs.yml` (cron-job.org calls it by name).
- Short failures: no message and no commit. A site failure must not stop the other sites.
- A green GitHub run does not prove the sites were read. Look for "read N posting(s)" in the log.
- The repo is public: no tokens, and no names of contacts, anywhere in it.
