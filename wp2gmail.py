#!/usr/bin/env python3
"""
wp2gmail - moves mail from WP Poczta (IMAP) to Gmail, 1:1.

Each message is fetched from WP as a raw RFC 822 file (exactly the same bytes,
headers, date and attachments) and inserted into Gmail with the Gmail API
method users.messages.import. This is NOT forwarding: in Gmail the message
looks as if it arrived directly from the original sender.

Usage (runs inside the .venv environment - run ./setup.sh first):
    ./run.sh --auth            # one-time Google sign-in
    ./run.sh --list-folders    # show the folders in WP
    ./run.sh --dry-run         # show what would be moved
    ./run.sh                   # single pass (e.g. from cron)
    ./run.sh --loop 120        # keep running, check every 120 s
(Windows: setup.bat / run.bat)
"""

import argparse
import configparser
import datetime
import imaplib
import io
import json
import logging
import logging.handlers
import os
import re
import sys
import time
from pathlib import Path

SCOPES = [
    "https://www.googleapis.com/auth/gmail.insert",
    "https://www.googleapis.com/auth/gmail.labels",
]
BASE_DIR = Path(__file__).resolve().parent
MAX_FAILURES = 3  # a message is skipped after this many failed attempts

log = logging.getLogger("wp2gmail")


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

class Config:
    def __init__(self, path: Path):
        cp = configparser.ConfigParser(inline_comment_prefixes=(";", "#"))
        if not cp.read(path, encoding="utf-8"):
            sys.exit(f"Config file not found: {path}\n"
                     f"Copy config.example.ini to config.ini and fill it in.")

        def p(value: str) -> Path:
            q = Path(value).expanduser()
            return q if q.is_absolute() else BASE_DIR / q

        wp = cp["wp"]
        self.imap_host = wp.get("host", "imap.wp.pl")
        self.imap_port = wp.getint("port", 993)
        self.imap_user = wp["user"]
        self.imap_password = wp["password"]
        self.folders = [f.strip() for f in wp.get("folders", "INBOX").split(",") if f.strip()]

        g = cp["gmail"] if cp.has_section("gmail") else {}
        self.credentials_file = p(g.get("credentials_file", "credentials.json"))
        self.token_file = p(g.get("token_file", "token.json"))
        self.add_inbox = _bool(g.get("add_to_inbox", "yes"))
        self.extra_label = (g.get("extra_label", "") or "").strip()
        self.keep_read_state = _bool(g.get("keep_read_state", "yes"))
        self.never_mark_spam = _bool(g.get("never_mark_spam", "no"))

        o = cp["options"] if cp.has_section("options") else {}
        self.after_import = (o.get("after_import", "move") or "move").strip().lower()
        if self.after_import not in ("move", "delete", "keep"):
            sys.exit("options.after_import must be: move, delete or keep")
        self.move_to_folder = (o.get("move_to_folder", "Moved-to-Gmail") or "").strip()
        self.initial_import = (o.get("initial_import", "new") or "new").strip().lower()
        self.since_date = None
        if self.initial_import == "date":
            raw_date = (o.get("since_date", "") or "").strip()
            if not raw_date:
                sys.exit("options.initial_import = date requires options.since_date (YYYY-MM-DD)")
            self.since_date = _parse_date(raw_date, "options.since_date")
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", self.initial_import):
            # shorthand: initial_import = 2026-12-01
            self.since_date = _parse_date(self.initial_import, "options.initial_import")
            self.initial_import = "date"
        elif self.initial_import not in ("new", "all"):
            sys.exit("options.initial_import must be: new, all or date")
        self.max_per_run = int(o.get("max_per_run", "200"))
        self.state_file = p(o.get("state_file", "state.json"))
        self.log_file = p(o.get("log_file", "wp2gmail.log"))


def _bool(v) -> bool:
    return str(v).strip().lower() in ("1", "yes", "true", "on", "tak")


def _parse_date(value: str, name: str) -> datetime.date:
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        sys.exit(f"{name}: invalid date '{value}', use the YYYY-MM-DD format, e.g. 2026-12-01")


_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def imap_date(d: datetime.date) -> str:
    """Date in IMAP format (01-Dec-2026), independent of the system locale."""
    return f"{d.day:02d}-{_MONTHS[d.month - 1]}-{d.year}"


# --------------------------------------------------------------------------- #
# State (which messages have already been moved)
# --------------------------------------------------------------------------- #

class State:
    """Remembers UIDVALIDITY and the highest moved UID for each folder."""

    def __init__(self, path: Path):
        self.path = path
        self.data = {}
        if path.exists():
            self.data = json.loads(path.read_text(encoding="utf-8"))

    def folder(self, name: str) -> dict:
        return self.data.setdefault(name, {})

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)


# --------------------------------------------------------------------------- #
# Gmail
# --------------------------------------------------------------------------- #

def gmail_credentials(cfg: Config, interactive: bool):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    creds = None
    if cfg.token_file.exists():
        creds = Credentials.from_authorized_user_file(str(cfg.token_file), SCOPES)
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            cfg.token_file.write_text(creds.to_json(), encoding="utf-8")
            return creds
        except Exception as e:  # token revoked / expired
            if not interactive:
                raise SystemExit(f"The Google token has expired or was revoked ({e}). "
                                 f"Sign in again: ./run.sh --auth")
    if not interactive:
        raise SystemExit("Not signed in to Google. Run: ./run.sh --auth")

    from google_auth_oauthlib.flow import InstalledAppFlow
    if not cfg.credentials_file.exists():
        raise SystemExit(f"Missing {cfg.credentials_file} (download it from Google Cloud Console).")
    flow = InstalledAppFlow.from_client_secrets_file(str(cfg.credentials_file), SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent")
    cfg.token_file.write_text(creds.to_json(), encoding="utf-8")
    try:
        os.chmod(cfg.token_file, 0o600)
    except OSError:
        pass
    return creds


class Gmail:
    def __init__(self, cfg: Config, interactive: bool = False):
        from googleapiclient.discovery import build
        self.cfg = cfg
        self.svc = build("gmail", "v1", credentials=gmail_credentials(cfg, interactive),
                         cache_discovery=False)
        self.extra_label_id = self._label_id(cfg.extra_label) if cfg.extra_label else None

    def _label_id(self, name: str) -> str:
        labels = self.svc.users().labels().list(userId="me").execute().get("labels", [])
        for lab in labels:
            if lab["name"].lower() == name.lower():
                return lab["id"]
        created = self.svc.users().labels().create(
            userId="me",
            body={"name": name, "labelListVisibility": "labelShow",
                  "messageListVisibility": "show"},
        ).execute()
        log.info("Created Gmail label: %s", name)
        return created["id"]

    def import_message(self, raw: bytes, seen: bool, flagged: bool):
        from googleapiclient.http import MediaIoBaseUpload

        labels = []
        if self.cfg.add_inbox:
            labels.append("INBOX")
        if not (self.cfg.keep_read_state and seen):
            labels.append("UNREAD")
        if flagged:
            labels.append("STARRED")
        if self.extra_label_id:
            labels.append(self.extra_label_id)

        # Always resumable=True: sends the raw bytes without repackaging them.
        # (The Google library's "multipart" mode breaks messages with non-ASCII bytes.)
        media = MediaIoBaseUpload(io.BytesIO(raw), mimetype="message/rfc822",
                                  chunksize=8 * 1024 * 1024, resumable=True)
        return self.svc.users().messages().import_(
            userId="me",
            body={"labelIds": labels},
            media_body=media,
            internalDateSource="dateHeader",
            neverMarkSpam=self.cfg.never_mark_spam,
            processForCalendar=False,
        ).execute()


# --------------------------------------------------------------------------- #
# IMAP (WP)
# --------------------------------------------------------------------------- #

def imap_quote(name: str) -> str:
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def imap_connect(cfg: Config) -> imaplib.IMAP4_SSL:
    m = imaplib.IMAP4_SSL(cfg.imap_host, cfg.imap_port, timeout=120)
    m.login(cfg.imap_user, cfg.imap_password)
    return m


def imap_check(typ, data, what):
    if typ != "OK":
        raise RuntimeError(f"IMAP {what} failed: {data!r}")
    return data


def parse_fetch(data):
    """Returns (raw_bytes, flags_text) from a UID FETCH (FLAGS BODY.PEEK[]) response."""
    raw, meta = None, b""
    for item in data:
        if isinstance(item, tuple):
            meta += item[0]
            raw = item[1]
        elif isinstance(item, bytes):
            meta += item
    m = re.search(rb"FLAGS \(([^)]*)\)", meta)
    flags = m.group(1).decode("ascii", "replace") if m else ""
    return raw, flags


def list_uids(m, criteria: str):
    typ, data = m.uid("SEARCH", None, criteria)
    imap_check(typ, data, "SEARCH")
    return sorted(int(x) for x in (data[0] or b"").split())


# --------------------------------------------------------------------------- #
# Main logic
# --------------------------------------------------------------------------- #

def process_folder(m, gmail, cfg: Config, state: State, folder: str, dry_run: bool, budget: int) -> int:
    typ, data = m.select(imap_quote(folder))
    imap_check(typ, data, f"SELECT {folder}")
    _, uv = m.response("UIDVALIDITY")
    uidvalidity = int(uv[0]) if uv and uv[0] else 0

    st = state.folder(folder)
    if st.get("uidvalidity") != uidvalidity:
        all_uids = list_uids(m, "ALL")
        first_run = "uidvalidity" not in st
        if not first_run:
            log.warning("[%s] UIDVALIDITY changed - continuing from the current mail.", folder)
            start = max(all_uids, default=0)
        elif cfg.initial_import == "all":
            start = 0
            log.info("[%s] First run: moving ALL messages (%d).", folder, len(all_uids))
        elif cfg.initial_import == "date":
            start = 0
            since = imap_date(cfg.since_date)
            n_since = len(list_uids(m, f"SINCE {since}"))
            log.info("[%s] First run: moving messages since %s (%d of %d).",
                     folder, cfg.since_date.isoformat(), n_since, len(all_uids))
        else:
            start = max(all_uids, default=0)
            log.info("[%s] First run: moving only NEW messages "
                     "(skipped %d existing).", folder, len(all_uids))
        st.clear()
        st.update({"uidvalidity": uidvalidity, "last_uid": start, "failures": {}})
        if first_run and cfg.initial_import == "date":
            st["since"] = cfg.since_date.isoformat()
        if not dry_run:
            state.save()

    last_uid = st["last_uid"]
    criteria = f"UID {last_uid + 1}:*"
    if st.get("since"):
        # SINCE uses the date of delivery to WP; new mail always matches it
        criteria += f" SINCE {imap_date(datetime.date.fromisoformat(st['since']))}"
    uids = [u for u in list_uids(m, criteria) if u > last_uid]
    if not uids:
        return 0
    uids = uids[:budget]
    log.info("[%s] New messages: %d", folder, len(uids))

    done_uids = []
    for uid in uids:
        typ, data = m.uid("FETCH", str(uid), "(FLAGS BODY.PEEK[])")
        imap_check(typ, data, f"FETCH {uid}")
        raw, flags = parse_fetch(data)
        if raw is None:  # the message disappeared in the meantime
            st["last_uid"] = uid
            continue
        seen, flagged = "\\Seen" in flags, "\\Flagged" in flags
        subject = _subject(raw)

        if dry_run:
            log.info("  [dry-run] UID %d, %d B, %s", uid, len(raw), subject)
            continue

        try:
            res = gmail.import_message(raw, seen, flagged)
        except Exception as e:
            fails = st["failures"].get(str(uid), 0) + 1
            st["failures"][str(uid)] = fails
            if fails >= MAX_FAILURES:
                log.error("[%s] UID %d (%s) - failed attempt %d, SKIPPING: %s",
                          folder, uid, subject, fails, e)
                st["last_uid"] = uid
                st["failures"].pop(str(uid), None)
                state.save()
                continue
            log.error("[%s] UID %d (%s) - import error (attempt %d/%d): %s",
                      folder, uid, subject, fails, MAX_FAILURES, e)
            state.save()
            break  # retry on the next pass, keeping the order

        st["last_uid"] = uid
        st["failures"].pop(str(uid), None)
        state.save()
        done_uids.append(uid)
        log.info("  -> Gmail id=%s  UID %d  %s", res.get("id"), uid, subject)

    if done_uids and cfg.after_import != "keep":
        finish_on_wp(m, cfg, done_uids)
    return len(done_uids)


def finish_on_wp(m, cfg: Config, uids):
    uid_set = ",".join(str(u) for u in uids)
    if cfg.after_import == "move":
        target = imap_quote(cfg.move_to_folder)
        if "MOVE" in m.capabilities:
            typ, data = m.uid("MOVE", uid_set, target)
            if typ == "OK":
                return
        typ, data = m.uid("COPY", uid_set, target)
        imap_check(typ, data, "COPY")
    typ, data = m.uid("STORE", uid_set, "+FLAGS.SILENT", r"(\Deleted)")
    imap_check(typ, data, "STORE \\Deleted")
    if "UIDPLUS" in m.capabilities:
        m.uid("EXPUNGE", uid_set)
    else:
        m.expunge()


def _subject(raw: bytes) -> str:
    from email.header import decode_header, make_header
    m = re.search(rb"^Subject:(.*(?:\r?\n[ \t].*)*)", raw[:65536], re.M | re.I)
    if not m:
        return "(no subject)"
    try:
        s = str(make_header(decode_header(m.group(1).decode("latin-1").strip())))
    except Exception:
        s = m.group(1).decode("utf-8", "replace").strip()
    s = re.sub(r"\s+", " ", s)
    return s[:80]


def run_once(cfg: Config, dry_run: bool) -> int:
    state = State(cfg.state_file)
    gmail = None if dry_run else Gmail(cfg)
    m = imap_connect(cfg)
    total = 0
    try:
        if cfg.after_import == "move" and not dry_run:
            m.create(imap_quote(cfg.move_to_folder))  # error = folder already exists
        budget = cfg.max_per_run
        for folder in cfg.folders:
            n = process_folder(m, gmail, cfg, state, folder, dry_run, budget)
            total += n
            budget -= n
            if budget <= 0:
                break
    finally:
        try:
            m.logout()
        except Exception:
            pass
    if total:
        log.info("Moved to Gmail: %d", total)
    return total


# --------------------------------------------------------------------------- #
# Lock against running twice at the same time
# --------------------------------------------------------------------------- #

class SingleInstance:
    def __init__(self, path: Path):
        self.path, self.fh = path, None

    def __enter__(self):
        self.fh = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            sys.exit(0)  # another copy is already running - exit quietly
        return self

    def __exit__(self, *exc):
        self.fh.close()


# --------------------------------------------------------------------------- #

def setup_logging(cfg: Config, verbose: bool):
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    log.setLevel(logging.DEBUG if verbose else logging.INFO)
    fh = logging.handlers.RotatingFileHandler(cfg.log_file, maxBytes=1_000_000,
                                              backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    log.addHandler(fh)
    log.addHandler(sh)


def main():
    ap = argparse.ArgumentParser(description="Moves mail from WP to Gmail 1:1 (IMAP -> Gmail API).")
    ap.add_argument("-c", "--config", default=str(BASE_DIR / "config.ini"))
    ap.add_argument("--auth", action="store_true", help="sign in to Google and save the token")
    ap.add_argument("--list-folders", action="store_true", help="show the folders in WP")
    ap.add_argument("--dry-run", action="store_true", help="only show what would be moved")
    ap.add_argument("--loop", type=int, metavar="SECONDS", help="keep running, every N seconds")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    cfg = Config(Path(args.config))
    setup_logging(cfg, args.verbose)

    if args.auth:
        g = Gmail(cfg, interactive=True)
        log.info("Signed in to Google. Token saved to %s", cfg.token_file)
        if g.extra_label_id:
            log.info("Label '%s' is ready.", cfg.extra_label)
        return

    if args.list_folders:
        m = imap_connect(cfg)
        typ, data = m.list()
        for line in data or []:
            print(line.decode("utf-8", "replace"))
        m.logout()
        return

    with SingleInstance(cfg.state_file.with_suffix(".lock")):
        if not args.loop:
            try:
                run_once(cfg, args.dry_run)
            except SystemExit:
                raise
            except Exception:
                log.exception("Pass failed")
                sys.exit(1)
            return
        log.info("Continuous mode: checking every %d s (Ctrl+C to stop).", args.loop)
        while True:
            try:
                run_once(cfg, args.dry_run)
            except SystemExit:
                raise
            except Exception as e:
                log.error("Pass failed: %s", e)
            time.sleep(args.loop)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
