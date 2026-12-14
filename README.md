# wp2gmail – WP mail to Gmail, 1:1

Every few minutes the script connects to WP Poczta over IMAP, fetches new
messages in their raw form and inserts them into Gmail through the Gmail API
(`users.messages.import`).

**What 1:1 means:** Gmail receives exactly the same message – the same bytes,
headers, sender, date and attachments. This is not "Forward". Replies go to the
original sender, and the message is sorted by its original date.
Gmail scans it for spam like any other incoming mail.

The script also:
- carries over the read state and the star (flag) from WP,
- adds a `WP` label so you can see where the message came from,
- after moving a message, files it in WP under `Moved-to-Gmail`
  (you can switch this to deleting or keeping it, see `config.ini`),
- remembers what it has moved, so it creates no duplicates,
- retries on the next pass if something fails (after 3 failed attempts it skips the message and logs it).

The Gmail permissions are minimal: the script can **insert** messages and
create labels, but it **cannot read** your Gmail.

---

## Step 1. Turn on IMAP in WP Poczta (once)

1. Sign in at poczta.wp.pl.
2. **Ustawienia (Settings) → IMAP/POP** → turn on **IMAP** (free).
3. If you use two-step login, generate a **mail-program password**
   (hasło do programu pocztowego) there and put that in `config.ini`
   instead of your normal password.

## Step 2. Create Gmail API access (once, about 10 minutes)

1. Go to <https://console.cloud.google.com/> and sign in with the Gmail
   account the mail should go **to**.
2. Create a new project (e.g. `wp2gmail`).
3. **APIs & Services → Library** → search for **Gmail API** → **Enable**.
4. **Google Auth Platform** (formerly "OAuth consent screen") → **Get started**:
   - app name: anything, e.g. `wp2gmail`; email: yours,
   - Audience: **External**,
   - finish the wizard.
5. **Audience** → **Publish app** (status "In production").
   Without this, in "Testing" mode, Google invalidates the sign-in every 7 days
   and the script would stop working. Google verification is **not needed**
   for use on your own account.
6. **Clients → Create client** → type **Desktop app** → **Create** →
   **Download JSON**. Save the file as `credentials.json` in the script folder.

## Step 3. Install (once)

You need Python 3.9 or newer (Mac: `brew install python` or python.org;
Windows: python.org, tick "Add to PATH").

The script runs in its own virtual environment (`.venv` in the script folder).
The libraries are installed only there, so there are no conflicts with the
system `pip` and no `externally-managed-environment` errors.

**Mac / Linux:**

```bash
cd ~/wp2gmail
chmod +x setup.sh run.sh
./setup.sh
```

**Windows:** run `setup.bat` in the script folder.

From now on, run the script with `./run.sh` (Windows: `run.bat`), which uses
`.venv` by itself. Nothing needs to be activated.

> If you move the folder somewhere else or upgrade Python,
> delete the `.venv` folder and run `./setup.sh` again.

Copy `config.example.ini` to `config.ini` and enter your WP login and password.

## Step 4. Sign in to Google (once)

```bash
./run.sh --auth
```

A browser opens. Choose your Gmail account. You will see the warning
"Google hasn't verified this app". That is expected, because the app is yours:
click **Advanced → Go to wp2gmail** and allow access. This creates `token.json`.

> If the script will run on a server without a browser (Raspberry Pi, VPS),
> do this step on your own computer and copy `token.json` to the server.

## Step 5. Check and run

```bash
./run.sh --list-folders   # folder names in WP
./run.sh --dry-run        # what would be moved (changes nothing)
./run.sh                  # single pass
```

**What to move on the first run** (`initial_import` in `config.ini`):

| Value | Effect |
|---|---|
| `new` (default) | only messages that arrive from now on |
| `all` | everything already in the folder, then new mail |
| `date` + `since_date = 2026-12-01` | messages since that date (inclusive), then new mail |
| `2026-12-01` | shorthand: same as `date` with that date |

It is the date the message was delivered to WP that counts (to the day).
`--dry-run` shows exactly which messages will be taken.

This setting applies **only on the first run**, because after that the script
keeps its place in `state.json`. To apply it again, delete `state.json`.
With `after_import = move` this is safe, because moved messages are no longer
in the Inbox. With `keep` it would create duplicates.

Send a test email to your WP address, run the script and check Gmail.

## Step 6. Run automatically

The script has to run on a device that is switched on. While the device is off,
nothing is lost: the mail waits in WP and is moved on the next pass.

**macOS (launchd, recommended):** a launchd agent runs the script every
5 minutes while you are logged in, and once at login.

1. Save the text below as `~/Library/LaunchAgents/local.wp2gmail.plist`,
   replacing `/Users/YOUR_USER/wp2gmail` (three places) with the full path of
   the script folder (run `pwd` there to see it):

   ```xml
   <?xml version="1.0" encoding="UTF-8"?>
   <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
   <plist version="1.0">
   <dict>
       <key>Label</key>
       <string>local.wp2gmail</string>
       <key>ProgramArguments</key>
       <array>
           <string>/Users/YOUR_USER/wp2gmail/WP to Gmail sync</string>
       </array>
       <key>WorkingDirectory</key>
       <string>/Users/YOUR_USER/wp2gmail</string>
       <key>StartInterval</key>
       <integer>300</integer>
       <key>RunAtLoad</key>
       <true/>
       <key>StandardOutPath</key>
       <string>/Users/YOUR_USER/wp2gmail/launchd.log</string>
       <key>StandardErrorPath</key>
       <string>/Users/YOUR_USER/wp2gmail/launchd.log</string>
   </dict>
   </plist>
   ```

2. Start it (it also starts by itself at every login):

   ```bash
   chmod +x "WP to Gmail sync"
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.wp2gmail.plist
   ```

3. Check it, or stop it:

   ```bash
   launchctl print gui/$(id -u)/local.wp2gmail | grep -E 'state|last exit|runs'
   launchctl bootout gui/$(id -u)/local.wp2gmail    # stop and unload
   ```

   `last exit code = 0` means the last pass succeeded. To remove the agent for
   good, run the `bootout` command and delete the plist file. After editing
   the plist, run `bootout` and then `bootstrap` again.

Notes:
- `StartInterval` is the interval in seconds (300 = 5 minutes).
- `WP to Gmail sync` is a small launcher that calls `run.sh`. Its file name is
  what macOS shows in **System Settings → General → Login Items & Extensions →
  App Background Activity**. The line "Item from unidentified developer" is
  normal for a local script. Don't switch the item off there, or the agent
  stops running.
- Passes missed while the Mac sleeps are not replayed; the next one runs after
  wake-up and picks up everything that arrived in the meantime.
- Moved messages are logged in `wp2gmail.log`. `launchd.log` only receives
  what the script prints outside its own log, such as a crash.

**Linux / Raspberry Pi (cron; also works on macOS):** run `crontab -e` and add
(every 5 minutes):

```
*/5 * * * * /home/YOUR_USER/wp2gmail/run.sh >/dev/null 2>&1
```

(on macOS the path starts with `/Users/YOUR_USER/`). Run `pwd` in the script
folder to see its full path.

> **Mac:** keep the script folder in your home folder (e.g. `~/wp2gmail`),
> **not** in Documents, Desktop or Downloads. macOS blocks launchd and cron
> from those folders and the script would fail with "Operation not permitted".

**Windows (Task Scheduler):**
1. Task Scheduler → **Create Task**.
2. Trigger: **At log on**.
3. Action: Program `C:\wp2gmail\.venv\Scripts\pythonw.exe`,
   arguments `wp2gmail.py --loop 180`, "Start in": `C:\wp2gmail`.
4. Settings: "If the task is already running: Do not start a new instance".

`--loop 180` means checking every 3 minutes in the background, with no window.

**24/7 without your own computer:** a Raspberry Pi, a NAS (e.g. Synology
with Python and its task scheduler) or a small free cloud machine
(e.g. Google Cloud e2-micro or Oracle Cloud "Always Free") with cron as above.

---

## Settings (`config.ini`)

| Option | Meaning |
|---|---|
| `folders` | WP folders to move, e.g. `INBOX` or `INBOX, Spam` |
| `after_import` | `move` = to a WP folder (default), `delete` = delete from WP, `keep` = leave it |
| `move_to_folder` | WP folder used by `after_import = move` |
| `initial_import` | `new` / `all` / `date` (or a `YYYY-MM-DD` date directly), first run only |
| `since_date` | start date for `initial_import = date` |
| `extra_label` | extra Gmail label (empty = none) |
| `keep_read_state` | read in WP → read in Gmail |
| `never_mark_spam` | `yes` = Gmail never puts these messages in Spam |

## Files

- `config.ini` – **contains your WP password**, don't share it
- `token.json` – access for inserting mail into Gmail, don't share it
- `state.json` – what has already been moved (don't delete it casually: with `keep` it would cause duplicates)
- `wp2gmail.log` – activity log
- `WP to Gmail sync` – launcher used by the macOS launchd agent (calls `run.sh`)
- `launchd.log` – output of the launchd agent outside the activity log (macOS)

## Troubleshooting

- **`LOGIN failed` / IMAP sign-in error** – IMAP is not turned on in WP, or a
  mail-program password is needed (two-step login).
- **"The Google token has expired"** – the Google Cloud app is in "Testing" mode.
  Publish it (step 2.5) and run `./run.sh --auth` again.
- **`No .venv environment`** – run `./setup.sh`.
- **`ModuleNotFoundError: No module named 'google'`** – the script was started
  with plain `python3` instead of `./run.sh`.
- **Gmail filters don't apply to moved messages** – Gmail may not apply them
  on import. Use the `extra_label` label to find them easily.
- Revoke access at any time: <https://myaccount.google.com/permissions>.
