# BrightSwipe

BrightSwipe is a Streamlit prototype for moderated testing with students who apply to software engineering internships and new-grad roles. It scores roles against the student's résumé, suggests résumé edits that trace to the student's own lines, fills exact repeats from saved answers, and sends nothing until the student approves. Employers, jobs, forms, candidate accounts, and confirmations are simulated. Supabase handles email sign-in and stores each student's profile, drafts, and applications.

The product requirements are in `docs/`: Part 1 defines the problem and Part 2 covers strategy, the prototype, and metrics. This code started from [Harishdsp/product_mgmt](https://github.com/Harishdsp/product_mgmt).

## Start it locally

Use Python 3.12. From this directory:

```bash
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m streamlit run app.py --server.address 127.0.0.1
```

On Windows, use `.\.venv\Scripts\python.exe`. Open the URL Streamlit prints, usually `http://127.0.0.1:8501`.

Without Supabase settings, the home screen offers **Try the sample account**: Jordan Lee, a fictional student with two résumés. It lasts until the page is refreshed. To sign in locally, set the three Supabase variables below and use a development project whose **Site URL** is `http://127.0.0.1:8501/`.

## Deploy to Vercel

[![Deploy with Vercel](https://vercel.com/button)](https://vercel.com/new/clone?repository-url=https%3A%2F%2Fgithub.com%2Fkartikeyamandhar%2Fbrightswipe&project-name=brightswipe&repository-name=brightswipe&env=SUPABASE_URL%2CSUPABASE_PUBLISHABLE_KEY%2CSUPABASE_SECRET_KEY)

1. Create a Supabase project and run the files in `supabase/migrations` in its SQL Editor, oldest first. If some are already in place, run only the newer ones, and run them before deploying this version.
2. Create the Vercel project from the repository root with the **Other** framework preset.
3. Set `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, and `SUPABASE_SECRET_KEY` in Vercel's Production environment and redeploy. Keep the secret key on the server.
4. In Supabase under **Authentication, URL Configuration**, set **Site URL** to the deployed URL, including `https://`. Keep `{{ .ConfirmationURL }}` in the **Confirm signup** and **Magic Link** templates. Add `{{ .Token }}` if students should also be able to type the code and skip the link.
5. Configure [custom SMTP](https://supabase.com/docs/guides/auth/auth-smtp) so people outside the Supabase team receive sign-in emails.

Optional settings:

| Variable | Effect |
|---|---|
| `BRIGHTSWIPE_EMAIL_DOMAINS` | Comma-separated university domains allowed to sign in, such as `ucla.edu`. Empty allows any address. |
| `BRIGHTSWIPE_PREVIEW` | Set to `1` to show Check my AI and the challenge page, which have not passed their gate. |
| `BRIGHTSWIPE_DEMO` | Set to `1` to offer the sample account next to sign-in. |

On Vercel, résumés are added one at a time, up to 3 MB each.

## How it works

| Part | File |
|---|---|
| Read résumés, write tailored copies | `resume.py` |
| Match scores, reasons, ranking | `matching.py`, `skills.json` |
| Résumé suggestions and the grounding check | `tailoring.py` |
| Saved answers, reconfirmation, delivery status | `workflow.py` |
| Storage for students and for the sample account | `store.py`, `accounts.py` |
| Screens | `views/`, `ui.py`, `ui.css`, `deck.*`, `swipe.js` |
| Employers, roles, and questions | `catalog.json` |
| Behavior settings, version, and release bars | `behaviors.json` |

The four behaviors are rules, with no language model, so the cost per application is zero and every result can be traced.

Match scores count required skills (60), helpful skills (15), graduation date (15), and whether a matched skill appears in the student's work (10). Sponsorship is never part of the score. Roles that rule out sponsorship rank below the rest for everyone, because Part 1 of the PRD says a student's visa answers are used only to fill matching questions.

Tailoring can reorder projects, reorder a skills line, or use the posting's name for the same skill. If the résumé lists a skill but no line shows it, the student is asked which line it belongs to. Anything the check can't trace is blocked, both when an edit is suggested and when the file is written.

Saved answers are reused when wording, response type, and choices all match. Graduation, location, sponsorship, and work authorization must be reconfirmed after 90 days or a new term. Term dates in `behaviors.json` are a sample calendar.

An application is **Pending** until the employer confirms it. After 24 hours without confirmation it shows **Not confirmed** and tells the student to apply directly. In the simulation, Lanternway Health never confirms.

## Tests and evals

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest
.venv/bin/python evals/run.py
```

Any change to a behavior makes the release test fail until the evals are run again with `python evals/run.py --record` and every bar passes. Raise the version in `behaviors.json` and write a short note with each change.

All eval cases are synthetic: 104 questions and 30 résumés, labeled by the authors. Two bars in the PRD need people and are not scored here, reviewer agreement on match scores and résumé usefulness. `python evals/run.py --review` writes `evals/review.csv` for reviewers. Replace the question set with real ones from pilot employers before students are invited.

## Check my AI (preview, off by default)

`checker.py` compares what any AI wrote with the student's own résumé and saved answers. It uses rules only and never writes text. Each line comes back Supported, Needs your word, or Not supported, with the reason and the résumé line it came from. A public page lets anyone try to sneak a lie past it.

It has not passed its gate, so the screens stay hidden unless `BRIGHTSWIPE_PREVIEW=1`. The bar was written before the checker was built: catch at least 95% of false rewrites and flag at most 10% of honest ones, decided on 200 rewrites from teammates. On the first blind set, written by a separate agent that never saw the checker, version 1 caught 48 of 50 false rewrites and flagged 44 of 50 honest ones. Flagging over 25% was the stop line, so tuning stopped there.

| File | Use |
|---|---|
| `check_results.json` | Recorded blind results and the release switch |
| `evals/check_gate.json` | The bar and the stop line |
| `evals/rewrites_dev.json` | Tuning set, not evidence |
| `evals/rewrites_blind_a.json` | First blind set, now spent |
| `evals/sealed/` | Second blind set, unopened |

```bash
python evals/check_rewrites.py evals/rewrites_blind_a.json --misses
```

Attempts from the public page go to `brightswipe_attempts` when Supabase is configured (`202612010001_check_attempts.sql`). Review each label before using one as a test case.

## Pilot metrics

`202611300001_prd_completion.sql` adds views that only the service role can read: `brightswipe_metric_returning` (north star), `brightswipe_metric_time`, `brightswipe_metric_new_students`, `brightswipe_metric_quality`, and `brightswipe_metric_cost`. The quality view includes how often students change an answer BrightSwipe filled in.

## Moderator guide

Ask the participant to "Find a role you would consider and prepare an application." Let them choose and talk through their decisions.

- Record where they hesitate, backtrack, or ask for help.
- Before approval, ask what they think the right swipe did and what the approve button will do.
- Ask which answers were reused, which still need them, and why.
- Ask whether they would accept each résumé edit for a real application.
- Ask how the effort compares with a recent Workday application.

To show specific behavior in the sample account: graduation date starts out needing reconfirmation, the Northstar backend role has a start-date question with different choices, two Quillfield roles rule out sponsorship, and **Skip ahead 24 hours** under Applications shows what happens when an employer never confirms.

## Known limits

- Saving from two open tabs keeps the last save. A role still can't be applied to twice.
- The missing-confirmation notice appears in the app only. No email is sent.
- Tailored résumés are plain single-column DOCX files; the original's layout isn't carried over.
- Referrals, the post-pilot paid tier, and a live Workday integration are not built.
