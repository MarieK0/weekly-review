# Weekly and monthly review

Automatic weekly and monthly reviews of your work, study and sport, written by Claude from data
collected on your Mac. Four parts work together:

| Part | When | What it does |
|---|---|---|
| **Weekly review** | Mondays 8:00 | Claude writes a review of the past week, split into Work, Uni and Private with a comparison with the week before at the end, saves it in `weeks/` and shows it to you in the chat of that run, with a visual overview on top (see below). |
| **Monthly review** | 1st of the month, 8:00 | The same for the past month in `months/`, with weekly trends, a list of work hours per day and a comparison with the month before. |
| **Chat log** | daily 0:00 | Notes when you were active in your claude.ai chats and their titles (no content), so they still count after you delete them. |
| **Activity export** | hourly (cron) | Saves when you were active in Claude Code, before Claude Code deletes old transcripts, and cleans up old data. |

The reviews run as scheduled tasks in the [Claude desktop app](https://claude.ai/download). The
scripts in this repo only collect and prepare the data; Claude reads their output and writes the
review in the language you choose.

## What the reviews contain

Both reviews use the same layout, so they are quick to scan:

| Section | What is in it |
|---|---|
| **Overview** | A few sentences on how the period went and a small table with the active time per area. |
| **💼 Work** | A table per project (active time, days, commits) and what moved forward, summarised from your commit messages. |
| **🎓 Uni** | A table per subject: active time at the computer, hours of your timetable and both together, plus a line on what happened in each subject. |
| **🏠 Private** | Private projects (e.g. a hobby website) and, as **🏃 Sport**, your activities from the sport source you choose (see [Sport sources](#sport-sources)): sessions, time and distance per sport; from [Hevy](https://www.hevyapp.com/) also working sets and exercises that got heavier; for runs with a pulse also pace, pulse and heartbeats per km, with a trend. |
| **💡 Notable** | One or two observations, e.g. very long days, a lot of work after midnight, subjects that were left lying, or apps that could not be assigned. |
| **📈 Compared with last week / month** | At the very end: a compact table with last period, this period and the change (▲/▼) for every area, commits and sport, plus two or three sentences on what changed most. |

Only active time counts as hours (see below). The **monthly review** additionally has:

- a table per week, so you can see the trend over the month,
- a **list of work hours per day** with the monthly sum, ready to pass on (e.g. for invoicing),
- gym progress for exercises you did several times (first → last session, heaviest set),
- two or three points for the next month,
- housekeeping: it checks that the chat log task runs and archives its leftover chats.

If a source is not set up or fails (e.g. a connector is missing), the review says so in
one sentence and carries on with the rest. If the previous period has less data (e.g. app
tracking started in the middle of it), the comparison says so instead of reporting it as a
real change.

### Example (made-up numbers)

> # Weekly review · Week 45 · 2–8 Nov
>
> A solid week: most of the time went into MyApp, and you made it to almost every lecture.
>
> | Area | Active | Timetable |
> |---|---:|---:|
> | 💼 Work | 14 h 20 min | |
> | 🎓 Uni | 6 h 40 min | 6 h 20 min |
> | 🏠 Private | 1 h 10 min | |
> | **Total** | **22 h 10 min** | |
>
> ## 💼 Work
>
> | Project | Active | Days | Commits |
> |---|---:|---:|---:|
> | MyApp | 11 h 05 min | 5 | 42 |
> | Website | 3 h 15 min | 2 | 9 |
>
> **MyApp:** the new export is done and the settings page got a cleanup. …
>
> ## 🏠 Private
>
> **Hobby website:** 1 h 10 min on the new character pages.
>
> ### 🏃 Sport
>
> 3 gym sessions (Upper 1, Lower 1, Upper 2, 58 working sets) and 2 runs with 9.1 km.
> Romanian deadlift went from 50 kg × 11 to 60 kg × 6.
>
> …
>
> ## 📈 Compared with last week
>
> | | Last week | This week | Change |
> |---|---:|---:|---:|
> | Active total | 18 h 40 min | 22 h 10 min | +3 h 30 min ▲ |
> | Work | 12 h 05 min | 14 h 20 min | +2 h 15 min ▲ |
> | Uni (timetable) | 7 h 50 min | 6 h 20 min | −1 h 30 min ▼ |
> | Sport sessions | 4 | 5 | +1 ▲ |
>
> More work and one more workout than last week; one lecture was cancelled.

## Getting the review in a chat

Each review run shows its review in its own chat in the Claude desktop app: first one visual
overview (key figures, where the time went, time and commits per project, timetable per
subject, sport and a comparison with the period before; only if a visualizer tool is
available), then the review itself. The run is not archived, so you find the review in the
sidebar as soon as your Mac is on. The last step of the prompts in `tasks/` says what the
overview contains; the language of the chat is `chat_language` in `settings.json`.

The saved file stays the full record, and the monthly review reads the weekly files. If you
would rather read the review in a normal Claude chat, for example to get a notification on
your phone, a scheduled task there can show the saved file instead:

- Connect the folder that contains this repo, so the task can read `weeks/` and `months/`.
- Let it run a few times after the review (e.g. hourly on Monday to Wednesday for the weekly
  review, on the 1st to 3rd for the monthly one), in case your Mac is off at 8:00.
- Have it show the newest review once and then leave a marker such as `weeks/.shown-2026-W45`
  (or `months/.shown-2026-10`); `cleanup` deletes old markers.
- Ask it for charts at the top (key numbers, active time per project or subject) and the review
  in your language below, keeping the layout and the comparison at the end.

## Where the data comes from

| Source | What is used | Needed for |
|---|---|---|
| Claude Code | Local transcripts in `~/.claude/projects`: only timestamps, the project folder and, for sessions outside your folders, the title the Claude app shows; no content | Active hours with Claude |
| [ActivityWatch](https://activitywatch.net/) | Active app and window title while you are at the computer | Hours in other apps (IDEs, Office, browser …) |
| ONLYOFFICE | Its list of recently opened documents | Assigning Office time to the right folder |
| claude.ai | Titles of your recent chats and when each was last active, no content (read from the list of recent chats in the Claude app's built-in browser) | Chats per area and active hours in chats |
| Git and GitHub | Your commits in local repos; commits, PRs and issues via the `gh` CLI | What moved forward per project |
| Study folders | Files changed in the period | Uni activity per subject |
| Timetable | Your personal iCal link | Attendance hours per course |
| Sport sources | Your activities, fetched with a Claude connector (e.g. Hevy or Strava) during the review | Sport, gym exercises and running performance |

Each source is optional; whatever is not set up is skipped.

## How the hours are counted

- **Claude Code:** for each of your messages, the time from Claude's reply up to your message
  (you were reading, testing and writing). If you write while Claude is still working, the time
  since your previous message counts. Gaps over 30 minutes count as a flat 5 minutes. Time in
  which Claude worked on its own does not count, and scheduled runs do not count either.
- **claude.ai chats:** the daily chat log sees when each chat was last active, so every chat
  counts as a flat 5 minutes per day you used it: a minimum, not the exact time. (Claude may read
  pages on claude.ai but not run scripts there, which exact times would need. You can still get
  them: run the output of `review.py chat-query` yourself in your browser's console on claude.ai
  and pass the result to `review.py save-chats`.) It does not matter where you chatted (Claude app, website or phone). A chat counts as working time if its title
  puts it in Uni, Work or one of your private projects; other private chats and unclear ones
  are listed in the review with their time, but add no hours. Windows of the Claude app itself
  are not counted, they would double Claude Code and the chats.
- **Other apps:** time in the active window while you were at the computer. It is assigned by
  project or file names in the window title, by app rules and by keywords (see `settings.json`).
- **Studying in the browser and elsewhere:** window titles that no rule matches (lecture slides
  from a download, a quiz page, a chat or web search about a course topic) are sorted by Claude
  at the start of each review (`review.py titles` / `save-titles`), and the decisions are kept in
  `titles.csv` so later reviews only ask about new titles. A title is sorted once it adds up to
  a minute in the period; in a browser 20 seconds are enough, so that looking something up (a
  web search and the pages opened from it) counts too. Titles that say nothing by themselves,
  like "ChatGPT", get the course running at that moment or what you did right before or after.
  Leisure (messengers, social media, videos) stays "unassigned" and does not count.
- **Claude sessions outside your folders:** a session of the Claude app without a project folder,
  or in a folder no rule knows, counts as Other at first. Claude sorts these sessions by their
  title in the same step as the window titles (`review.py titles` lists them, `sessions.csv`
  keeps the titles), and from then on their time counts towards that project or subject.
- **Uni totals:** if you are active on your laptop during a timetable course, that time is
  already part of the timetable hours, so the Uni total counts it only once.
- **Areas and projects** come from the folder you work in: your work folder, study folders
  (one subject per subfolder) and private folders, all set in `settings.json`.
- Simultaneous time (two Claude sessions, Claude Code and a chat, or Claude Code and an IDE) only
  counts once.

## Sport sources

Sport is optional. Choose one or more sources with `sport_sources` in `settings.json` and connect
them once under *Connectors* in the Claude app; after that no login in a browser is needed.

| Value | What you get | Good to know |
|---|---|---|
| `"hevy"` | Gym workouts with exercises, sets and weights | Hevy's connector docs ask for no paid plan. Hevy does not know runs or other sports. |
| `"healthfit"` | All workouts in Apple Health, e.g. from an Apple Watch: runs with distance and pulse, hikes, rides … | Needs the iPhone app [HealthFit](https://apps.apple.com/app/healthfit/id1202650514) (paid once). No connector and no login: it exports to iCloud Drive, and `healthfit.py` reads the files on your Mac. See below. |
| `"strava"` | All activities, and the pulse of runs if the connector returns it | Strava's connector needs a [Strava subscription](https://support.strava.com/en-us/articles/15401531-strava-mcp-connector). Not tested yet, reports are welcome. |
| another name | Whatever the Claude connector with that name returns | Not tested. Claude passes the activities on in the same simple format as for Strava. |

- `["hevy", "healthfit"]` uses both: exercises from Hevy, everything else from HealthFit. A workout
  that several apps wrote to Apple Health only counts once.
- `["hevy", "strava"]` uses both; weight training then only comes from Hevy, so it does not count twice.
- `[]` (or no entry) leaves sport out.
- The reviews do not read strava.com in the browser: Strava's
  [API policy](https://www.strava.com/legal/api_policy) forbids automated reading of the website.

To set up HealthFit on the iPhone (names may differ a little between versions): allow it to read
Apple Health; in the *More* tab turn on *iCloud Drive* under *Other Platforms* with FIT as the format;
set *Synchronization* in its settings to *Automatic*; allow *Background App Refresh* for it in the iOS
settings. Older workouts can be selected in the list and exported to iCloud Drive once. With
`fit_dir` in `settings.json` any other folder with FIT files is read instead (not tested).

## Running performance

This needs a sport source that knows runs and their pulse (Hevy does not). For every run with a
pulse the review shows **heartbeats per km** (average pulse × pace): how many heartbeats one kilometre costs. Lower is better. The number falls when you run
the same pace with a lower pulse, or faster with the same pulse, so it shows progress that pace
alone would miss. From HealthFit it is worked out from the recording,
over the stretches in motion that have a pulse reading; from other sources from the average pulse, the
time in motion and the distance.

The trend compares the median of the last 4 runs with the 4 before them (from the last 120
days; 3 against 3 while there are fewer than 8 runs, and no trend under 6), outdoor and
treadmill runs apart: on a treadmill the watch only estimates the distance.
Single runs differ by a few percent (sleep, heat, breaks), so a change under 3 % counts as
"about the same".

## Requirements

- macOS, Python 3.9 or newer (the built-in `/usr/bin/python3` is fine), no extra packages.
- The Claude desktop app with scheduled tasks and the built-in browser.
- Optional: ActivityWatch, the [GitHub CLI](https://cli.github.com/) (`gh`, logged in), an account
  with a sport source (see [Sport sources](#sport-sources)), an iCal link to your timetable, ONLYOFFICE.

## Setup

1. Clone the repo to `~/weekly-review` (the task prompts use this path; adjust them if you put
   it somewhere else).
2. Copy `settings.example.json` to `settings.json` and fill it in (see below).
3. Install ActivityWatch, allow it under *Accessibility* in System Settings and enable
   *Start at login* in its menu bar icon:
   ```bash
   brew install --cask activitywatch
   ```
4. Run the export every hour with cron (`crontab -e`):
   ```
   15 * * * * (cd ~/weekly-review && /usr/bin/python3 export.py && /usr/bin/python3 review.py cleanup) > ~/weekly-review/last-run.log 2>&1
   ```
5. In the Claude desktop app, create three scheduled tasks with the prompts from `tasks/`
   (the part below the `---` header) and these schedules:

   | Task | Schedule |
   |---|---|
   | `weekly-review` | Mondays 8:00 |
   | `monthly-review` | 1st of the month, 8:00 |
   | `log-claude-chats` | daily 0:00 |

6. Log in to claude.ai once in the Claude app's built-in browser. If you want sport in the reviews,
   connect your sport source once under *Connectors* in the Claude app.

To check everything, run `python3 review.py data week` and read the output (without sport: that only
comes in when Claude has fetched it just before).

## settings.json

| Key | Meaning |
|---|---|
| `review_language` | Language Claude writes the review in, e.g. `"English"`. |
| `chat_language` | Optional: another language for showing the review in the chat (default: `review_language`). |
| `area_names` | Names the review uses for the areas Work, Uni, Private and Other. |
| `work_dir` | Folder with everything work related. Files directly in it (invoices etc.) count as Work/Admin. |
| `work_projects_dir` | Folder whose subfolders are your work projects (defaults to `work_dir`). Copies like `MyApp-feature` count as `MyApp`. |
| `uni_dirs` | Study folders. The value is a default subject, or `""` if the subject is the subfolder's name. Term folders like `Semester3` are skipped, so `~/Uni/Semester3/Java` is the subject `Java`. |
| `term_folder_pattern` | Optional regex for those term folders (default `^(semester\|term)\s*\d+$`). |
| `private_dirs` | Folders that count as Private, each as its own project. |
| `repo_subjects` | Folder or repo name prefix → subject, e.g. for GitHub Classroom repos. |
| `apps` | Part of an app name → `"Area/Project"`, used when the window title gives nothing away. |
| `ignore_apps` | Apps to leave out completely, by their full name, e.g. a game that Claude controls on its own. They count neither as working time nor as "unassigned". |
| `keywords` | `"Area/Project"` (or just `"Area"`) → words in window titles, e.g. browser tabs. |
| `timetable_ical` | iCal link of your timetable. Keep it private; `settings.json` is never committed. |
| `timetable_subjects` | Course code → subject, e.g. `{"DB": "Databases"}` counts the course `07_DB2VO` as Databases. Courses without a match get their own row. |
| `sport_sources` | Where sport comes from, e.g. `["hevy", "healthfit"]`, see [Sport sources](#sport-sources). `[]` leaves sport out. |
| `context_default` | Optional `"Area"` or `"Area/Project"` for generic titles like "ChatGPT" when no course or other activity is around them, e.g. `"Uni"`. Without it, that time stays unassigned. |

Everything else falls into Other, named after its top folder in your home directory. A Claude
session there is sorted by its title, see "How the hours are counted".

## Files

| File | Purpose |
|---|---|
| `common.py` | Settings and the mapping from folders to area and project. |
| `export.py` | Hourly: writes the spans in which you were active in Claude Code to `claude-activity.csv`, remembers the titles of sessions outside your folders (`sessions.csv`) and records which documents were opened in ONLYOFFICE (`documents.csv`). |
| `activitywatch.py` | Reads app and window activity from ActivityWatch and assigns it. |
| `healthfit.py` | Reads the workouts HealthFit exports to iCloud Drive. |
| `review.py` | `data week\|month` prints all data for a period as Markdown (ending with the comparison with the previous period), with `--sport` including the sport Claude has just fetched, `sport-query` tells Claude what to fetch from the sport sources, `titles` and `save-titles` sort window titles and Claude sessions outside your folders (decisions in `titles.csv`), `save-chats`, `sort-chats` and `projects` are used by the chat log task, `chat-query` is for exact chat times by hand (times in `chat-activity.csv`, days and areas in `chats.csv`), `cleanup` deletes old data. |
| `tasks/` | Prompts of the three scheduled tasks. |

## Privacy and cleanup

Everything stays on your Mac; the only network requests go to GitHub (via `gh`), your
timetable link, claude.ai (in the Claude app's browser) and your sport sources (through Claude's connectors). Your data files
(`settings.json`, the CSVs, `weeks/`, `months/`) are in `.gitignore`.

- No message or chat content is stored, only times, folder names, chat titles (with the id
  claude.ai gives a chat), the window titles Claude sorted (`titles.csv`) and the titles of Claude
  sessions outside your project folders (`sessions.csv`). The chat log only
  reads the list of recent chats and never opens a chat.
- Sport is read during the review. The scripts store no copy of it, and GPS positions in HealthFit's
  files are ignored; Hevy workouts are read from
  the local transcript Claude Code keeps of that session. Claude is told only to read from the
  connectors, even if they could also change something.
- The CSVs (including `titles.csv`) and ActivityWatch entries keep only the current and the two
  previous months (enough for the monthly review to compare the past month with the one before).
- The reviews are saved as Markdown in `weeks/` and `months/`. A weekly review is deleted a week
  after its month has a monthly review, a monthly review after 12 months.
- The chat log archives its own runs. The review runs stay open, because their chat is where
  you read the review; the monthly review archives the older ones (all but the newest weekly
  run), so the sidebar stays tidy.

## Caveats

- It reads Claude Code's local transcripts, the answers of the sport connectors and the
  page with your recent chats on claude.ai; all of them can change without notice. If the page
  changes, the chat log reports an error or finds no chats, and the reviews carry on without chat times.
- Paths for ONLYOFFICE assume macOS.
