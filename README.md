# Margin

Margin is the desk I wanted for messy notes. I paste a meeting note, a voice-note transcript, or a brain dump. It gives me a short summary and the actions, with an owner and a due date when the note actually has them. Those actions stay in one ledger, ranked by what needs me first.

It runs as a Python and SQLite application, with individual accounts and
account-scoped notes, actions, and preferences. Optional AI processing and
account email delivery are configured on the server.

## Architecture

The browser UI is served by the Python application. Its JavaScript calls the
same host through relative `/api/...` URLs, so the page and API share an origin
and need no CORS setup or separate frontend build. The backend uses Python's
standard-library WSGI interface and SQLite.

Deploy the whole app as one Render web service. Its
`render.yaml` configures the app and health check. You can set the SQLite
location with `MARGIN_DATA_DIR` or the complete database file path with
`MARGIN_DB_PATH`. The free Render service uses ephemeral storage, so this
database is not durable across restarts or deploys. Account access prevents
other signed-in users from accessing your notes through the app; the database
itself is still stored on the hosting provider, and free-tier data can be lost.
Existing legacy notes without an account owner are left unassigned during the
account migration and are not shown to any account.

## Run it

You need Python 3.10 or newer. From this folder:

```bash
python app.py
```

Open http://127.0.0.1:5050

On Windows, if `python` is not on your path, try `py -3 app.py`. Leave the window open. Notes are stored in `data/margin.db`, which is not part of the repository.
Account creation and recovery require the SMTP settings described below.

## Deploy on Render

The root `render.yaml` defines a single Python web service. Connect the public
GitHub repository in Render and create a Blueprint from it. Render runs the
test suite at build time, starts the app with `python app.py`, and checks
`/healthz`. The app serves its own frontend and API; no Netlify site, CORS
configuration, or frontend URL setting is needed.

The Blueprint uses the Free plan in the Virginia region, binds to `0.0.0.0`,
and uses Render's `PORT`. The build command runs the unit tests; the start
command is `python app.py`. Free web services spin down after inactivity, and
their filesystem is ephemeral: saved notes can be lost on restart or deploy.
Do not treat the hosted SQLite database as durable storage. A persistent disk
or a different database would be needed for restart durability; neither is
configured by this project. Never commit `.env` or database files. `wsgi.py`
remains available as an optional WSGI entry point for other hosts; Render uses
`app.py`.

### Accounts and privacy

Sign-up requires SMTP so Margin can send email-verification and password-reset
links. Set `MARGIN_PUBLIC_URL`, `MARGIN_SMTP_HOST`, `MARGIN_SMTP_PORT`,
`MARGIN_SMTP_USERNAME`, `MARGIN_SMTP_PASSWORD`, and `MARGIN_SMTP_FROM` in the
hosting provider's environment settings. Use the actual HTTPS URL for
`MARGIN_PUBLIC_URL`. These values are not needed to start the server, but
account registration and recovery will not work until delivery is configured.
For local development, copy `.env.example` to `.env` and add SMTP credentials;
never commit those credentials.

Passwords are stored as salted PBKDF2 hashes. Session cookies are HttpOnly,
SameSite=Lax, and Secure on HTTPS requests; state-changing API requests require
a session-bound CSRF token. Notes, actions, and personal settings are scoped
to the signed-in account. Notes entered into AI processing may be sent to the
configured model provider. Account email addresses are sent through the
configured SMTP service. The app does not claim that hosted data is stored
only on the user's computer.

The public source repository is [Tsholodev/margin](https://github.com/Tsholodev/margin).

The three sample notes are in `samples/`. The Capture screen has a button for each one. They were checked against Thursday 17 December 2026. Words like "Friday" and "next Tuesday" are counted from the day you paste the note, so the dates move if you open it on another day.

Run the tests:

```bash
python -m unittest discover -s tests -t . -v
```

### Optional model

The default reader is local. If you want a hosted model as well, copy `.env.example` to `.env` and set:

```
MARGIN_API_KEY=your-key
MARGIN_API_BASE=https://api.openai.com/v1
MARGIN_MODEL=gpt-4o-mini
```

Any OpenAI-compatible chat endpoint works, including free tiers such as Groq. If the model is missing, slow, or returns something unusable, Margin keeps the local reading and says so. The key stays in `.env` and is gitignored.

## What it does

**Capture.** Paste a note and press "Read the note". You get a summary of what was decided, then the actions. "Add to the ledger" keeps them.

**Ledger.** Every open action from every note, in one list.

- Due today comes before due tomorrow, which comes before later.
- Put your name in the box at the top. Tasks assigned to you, and tasks the note gives to "I", are marked yours and sit a step higher than someone else's task on the same day.
- Someone else's task stays visible, labelled "Waiting on", so it does not disappear and it does not clog the top.
- A blocked chase or a hard date is flagged. A hard date months away does not jump the queue.
- Create an action from a saved note, edit its wording, owner, due date, and priority, complete or reopen it, dismiss it, or delete it. Filter by open, completed, or dismissed status, and search or narrow open actions by owner, due soon, or project.

**Ask.** Ask about the notes you have already kept. The answer is quoted from those notes, with the matching actions beside it. It will say when nothing matches, rather than invent a memory. With a model key, it may phrase the answer, and the quotes stay on the page.

## Decisions

I wanted something I would actually open after a meeting, so I kept the loop short: paste, read, keep, see what is first.

The reader is a set of rules, not a model call, because the brief has to run for someone who does not want to spend money or create an account. Weekdays, "tomorrow", "this weekend", "the 20th", and "8 January" are resolved against today. "March 1957" in "minutes from March 1957" is a source, not a deadline. "We agreed to…" stays in the summary and does not become a task. A line that starts with a name only becomes a task when a verb follows, so a status update ("Sam: the drop-off is still ugly") is not Sam's homework.

The summary is the point of the note. Action lines are listed underneath, so the summary does not repeat them.

Ranking is the organising idea. A single list sorted by "when, then whose" was more useful to me than a board of columns. I can see what is due, what is done, and what matters most without dragging cards around.

Python's standard library is the whole stack: a small web server, SQLite, and no `pip install`. That was deliberate. One command is harder to break than a frontend build.

## How I used AI

I built the initial version with Grok in Cursor. I used it to draft the reader,
ledger, page, and tests, then ran the tests against all three sample notes and
clicked through the app in a browser. When a result was wrong, I changed the
rule and kept the sample unchanged rather than tuning the input to flatter the
reader.

For the deployment-readiness pass, I used Copilot in VS Code to inspect the
frontend/API connection, adapt the app to WSGI hosting, configure the SQLite
database path, and add tests for the health endpoint and invalid dates. I ran
the Python test suite after the changes. AI suggestions were checked against
the code and test results; they do not replace review of extraction quality or
the privacy implications of hosting user notes.

## Where the AI got it wrong

The first reader dropped a real task. In the voice note, this line:

> Also email Dr Okonkwo to ask if I can cite the interview, ideally by Monday.

The test expected four actions and got three. The reader treated the first word as the verb. "Also" hid "email", so the line never counted. I now ignore a leading Also, And, or Please before looking for the verb. That email is an action, owned by me, due the coming Monday.

## With more time

I would let you rewrite an action's wording in the ledger, not only its date. I would add a real reminder the evening before something is due. I would try a small local model as the reader, and keep these rules as the fallback when it has no answer. I would also export the ledger to a calendar, and be stricter about pronouns than "I told Amir I would read his draft".
