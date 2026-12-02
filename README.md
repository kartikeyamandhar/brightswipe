# BrightSwipe

BrightSwipe is a Streamlit prototype for moderated testing with students who apply to software engineering internships and entry-level roles. Employers, jobs, application forms, and receipts are simulated. Supabase handles email sign-in and stores each user's application history.

## Deploy to Vercel

[![Deploy with Vercel](https://vercel.com/button)](https://vercel.com/new/clone?repository-url=https%3A%2F%2Fgithub.com%2FHarishdsp%2Fproduct_mgmt&project-name=brightswipe&repository-name=brightswipe&env=SUPABASE_URL%2CSUPABASE_PUBLISHABLE_KEY%2CSUPABASE_SECRET_KEY)

1. Create a Supabase project and run [`supabase/migrations/202611250001_application_history.sql`](supabase/migrations/202611250001_application_history.sql) in its SQL Editor.
2. Use the deploy button to clone the repo into your own GitHub account and create a Vercel project. You can also fork the repo and import your fork in Vercel. Use the repository root and the **Other** framework preset if Vercel asks. The repository configures the Python runtime and app routing.
3. Set `SUPABASE_URL` to the Supabase project URL and set `SUPABASE_PUBLISHABLE_KEY` and `SUPABASE_SECRET_KEY` to the corresponding project API keys. Enter these in Vercel's environment settings for Production. Redeploy if you added them after the first deploy.
4. In Supabase under **Authentication → URL Configuration**, set **Site URL** to the deployed Vercel URL, including `https://`. Email sign-in links use this URL. Keep the confirmation link (`{{ .ConfirmationURL }}`) in the **Confirm signup** and **Magic Link** email templates.
5. Configure [custom SMTP](https://supabase.com/docs/guides/auth/auth-smtp) in Supabase to send sign-in links to people outside the Supabase project team. Open the deployment URL, request a sign-in link, and open it to reach **My Applications**.

Keep the Supabase secret key in server-side environment variables. The landing page loads without Supabase credentials. Sign-in and the application workflow need the Supabase setup above.

## Start the prototype

From this directory, run the following with Python 3.12.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1
```

Open the local URL printed by Streamlit, typically `http://127.0.0.1:8501`. On macOS or Linux, use `.venv/bin/python` for the last two commands.

Run from this directory so Streamlit loads the supplied theme and upload settings. To sign in locally, set the same three Supabase environment variables before starting Streamlit and use a separate development Supabase project whose **Site URL** is `http://127.0.0.1:8501/`.

## Hosted prototype

The Vercel deployment uses `api/index.py` as an ASGI entrypoint and `vercel.json` to route the app and its WebSocket. On Vercel, add résumés one at a time, up to 3 MB per file. Profile details, uploaded files, and draft answers are held in the active session. A refresh or server reconnect may clear that session. Approved simulations are saved in **My Applications**.

## Suggested demonstration

1. Sign in by email and set up your profile. Enter test contact and education details, answer the built-in hybrid-work, sponsorship, and work-authorization questions, and upload a résumé. You can manually upload one of the fictional résumé PDFs in `sample_resumes/`.
2. Browse **Northstar Systems**. Expand the first job’s full description, then skip it. Prepare an application for **Backend Software Engineering Intern** and choose **Backend**.
3. Inspect **Filled from your profile** and compare it with **Needs your attention**. Exact saved answers, including sponsorship and work authorization, are reused. A start-date question with different choices and an unsaved project prompt are left blank. Demographic answers still need explicit confirmation.
4. To demonstrate custom reuse, select **Edit profile and saved answers** from the review screen. Choose **Add custom question**, enter the exact project prompt as a free-text question, and save an answer. Return to the application and find it under **Filled from your profile**. For single-choice questions, enter the choices in their original order.
5. Complete the remaining questions, preview the application, and approve the simulated submission. Check the receipt and continue to the next job.

Drag or swipe on a job card to navigate. The **Skip** and **Prepare application** buttons offer the same actions.

## Moderator guide

Ask the participant to **“Find a role you would consider and prepare an application.”** Let them choose a role and talk through their decisions. Use the demo route above if you need to show specific behaviors afterward.

- Record where they hesitate, backtrack, or ask for help.
- Before approval, ask what they think the right swipe did and what will happen when they press the approval button.
- Ask them to point out which answers were reused, which still need attention, and why.
- Ask how the effort compares with a recent Workday application and what would make them comfortable approving a real submission.

Take notes separately. Use fictional details when real personal information is unnecessary.

Employer, job, and question fixtures are defined in `catalog.json`. Update the fixture to change the sample catalog.
