"""Staff accounts, login / logout (working hours) and pay, in a SEPARATE database: data/staff.db.

Guest memory, orders and specials live in restaurant.db; staff data never mixes with it.

    python -m app.staff add charan --role manager --name "Charan Vemuri" --rate 20
    python -m app.staff login charan          # start a shift (clock in)
    python -m app.staff logout charan         # end the shift (clock out)
    python -m app.staff list                  # manager only
    python -m app.staff pay week              # manager only: hours x rate per person
    python -m app.staff role USER team_head | rate USER 18.50 | disable USER   (manager only)

Rules:
  * Passwords are stored only as salted PBKDF2-SHA256 hashes, never in plain text.
  * 3 wrong passwords lock the account for 5 minutes. The error never says which part was wrong.
  * A login starts a shift and a logout ends it; worked hours x hourly rate = pay.
    A shift that was never logged out is flagged "missing logout" (0 h) for the manager to check.
  * Only a manager or team head may change the menu (specials, weekend specials).
  * Only a manager may add staff, change roles or rates, disable accounts or see pay.
  * Every login, failed login, lockout, logout, refused action and account change is logged.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import os
import sqlite3
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STAFF_DB = PROJECT_ROOT / "data" / "staff.db"

ROLES = ["manager", "team_head", "waiter", "chef", "cashier"]
MENU_ROLES = {"manager", "team_head"}          # may change specials / weekend specials
MAX_FAILED = 3
LOCK_MINUTES = 5
MIN_PASSWORD = 8
ITERATIONS = 200_000

SCHEMA = """
CREATE TABLE IF NOT EXISTS staff (
    username TEXT PRIMARY KEY, full_name TEXT NOT NULL, role TEXT NOT NULL,
    pw_hash TEXT NOT NULL, salt TEXT NOT NULL, hourly_rate REAL NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1, failed INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS shifts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL REFERENCES staff(username),
    login_at TEXT NOT NULL, logout_at TEXT, ended_by TEXT);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, username TEXT, event TEXT NOT NULL,
    detail TEXT);
"""


class LoginError(PermissionError):
    """Wrong username or password, locked or disabled account."""


class NotAllowed(PermissionError):
    """The signed-in staff member's role may not do this."""


@dataclass(frozen=True)
class StaffSession:
    username: str
    full_name: str
    role: str

    @property
    def can_edit_menu(self) -> bool:
        return self.role in MENU_ROLES

    @property
    def label(self) -> str:
        """How the person appears in the specials history: 'charan (team_head)'."""
        return f"{self.username} ({self.role})"


def hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return digest.hex(), salt.hex()


def _ts(moment: datetime) -> str:
    return moment.replace(microsecond=0).isoformat()


class StaffDB:
    def __init__(self, path: str | Path | None = DEFAULT_STAFF_DB):
        """path=None keeps the staff database in memory (tests)."""
        if path is not None:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(":memory:" if path is None else str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    # ---------------------------------------------------------------- helpers
    def _log(self, username: str | None, event: str, detail: str = "", now: datetime | None = None) -> None:
        self.conn.execute("INSERT INTO events (at, username, event, detail) VALUES (?, ?, ?, ?)",
                          (_ts(now or datetime.now()), username, event, detail))
        self.conn.commit()

    def _row(self, username: str):
        return self.conn.execute("SELECT * FROM staff WHERE username = ?", (username.strip().lower(),)).fetchone()

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM staff").fetchone()[0]

    def events(self, username: str | None = None) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM events" + (" WHERE username = ?" if username else "")
                                 + " ORDER BY id", (username,) if username else ()).fetchall()
        return [dict(r) for r in rows]

    def _require_manager(self, by: StaffSession | None, action: str) -> None:
        if self.count() == 0 and action == "add":
            return                                   # the very first account: no one to ask yet
        if by is None or by.role != "manager":
            self._log(by.username if by else None, "denied", action)
            raise NotAllowed("Only a manager can manage staff accounts and pay.")

    # --------------------------------------------------------------- accounts
    def add_staff(self, username: str, full_name: str, role: str, password: str,
                  hourly_rate: float = 0.0, by: StaffSession | None = None) -> None:
        self._require_manager(by, "add")
        username = username.strip().lower()
        if self.count() == 0 and role != "manager":
            raise ValueError("The first account must be a manager.")
        if role not in ROLES:
            raise ValueError(f"role must be one of {ROLES}")
        if not username.isidentifier():
            raise ValueError("username: letters, digits and _ only")
        if len(password) < MIN_PASSWORD:
            raise ValueError(f"password must be at least {MIN_PASSWORD} characters")
        if hourly_rate < 0:
            raise ValueError("hourly rate cannot be negative")
        if self._row(username):
            raise ValueError(f"'{username}' already exists")
        pw_hash, salt = hash_password(password)
        self.conn.execute("INSERT INTO staff (username, full_name, role, pw_hash, salt, hourly_rate, created_at) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?)",
                          (username, full_name, role, pw_hash, salt, hourly_rate, _ts(datetime.now())))
        self.conn.commit()
        self._log(by.username if by else username, "account_added", f"{username} as {role}")

    def set_role(self, username: str, role: str, by: StaffSession) -> None:
        self._require_manager(by, "role")
        if role not in ROLES:
            raise ValueError(f"role must be one of {ROLES}")
        self._update(username, "role", role, by)

    def set_rate(self, username: str, rate: float, by: StaffSession) -> None:
        self._require_manager(by, "rate")
        if rate < 0:
            raise ValueError("hourly rate cannot be negative")
        self._update(username, "hourly_rate", rate, by)

    def disable(self, username: str, by: StaffSession) -> None:
        self._require_manager(by, "disable")
        if username.strip().lower() == by.username:
            raise ValueError("You cannot disable your own account.")
        self._update(username, "active", 0, by)

    def _update(self, username: str, column: str, value, by: StaffSession) -> None:
        if not self._row(username):
            raise ValueError(f"No staff member '{username}'")
        self.conn.execute(f"UPDATE staff SET {column} = ? WHERE username = ?", (value, username.strip().lower()))
        self.conn.commit()
        self._log(by.username, f"{column}_changed", f"{username} -> {value}")

    def list_staff(self, by: StaffSession) -> list[dict]:
        self._require_manager(by, "list")
        rows = self.conn.execute("SELECT username, full_name, role, hourly_rate, active FROM staff ORDER BY role, username")
        return [dict(r) for r in rows]

    # --------------------------------------------------------- login / logout
    def open_shift(self, username: str):
        return self.conn.execute("SELECT * FROM shifts WHERE username = ? AND logout_at IS NULL",
                                 (username,)).fetchone()

    def login(self, username: str, password: str, now: datetime | None = None,
              start_shift: bool = True) -> StaffSession:
        """Check the password; start a shift if the person is not already on one.
        start_shift=False only checks who it is (a manager approving an account or reading pay)."""
        now = now or datetime.now()
        row = self._row(username)
        if row is None:
            self._log(username.strip().lower(), "login_failed", "unknown user", now)
            raise LoginError("Invalid username or password.")
        if not row["active"]:
            self._log(row["username"], "login_failed", "disabled", now)
            raise LoginError("This account is disabled. Please ask a manager.")
        if row["locked_until"] and now < datetime.fromisoformat(row["locked_until"]):
            self._log(row["username"], "login_failed", "locked", now)
            raise LoginError(f"Too many wrong passwords. Try again after "
                             f"{datetime.fromisoformat(row['locked_until']):%H:%M}.")
        candidate, _ = hash_password(password, bytes.fromhex(row["salt"]))
        if not hmac.compare_digest(candidate, row["pw_hash"]):
            failed = row["failed"] + 1
            locked = _ts(now + timedelta(minutes=LOCK_MINUTES)) if failed >= MAX_FAILED else None
            self.conn.execute("UPDATE staff SET failed = ?, locked_until = ? WHERE username = ?",
                              (0 if locked else failed, locked, row["username"]))
            self.conn.commit()
            self._log(row["username"], "locked" if locked else "login_failed", f"attempt {failed}", now)
            raise LoginError("Invalid username or password."
                             + (f" The account is locked for {LOCK_MINUTES} minutes." if locked else ""))
        self.conn.execute("UPDATE staff SET failed = 0, locked_until = NULL WHERE username = ?", (row["username"],))
        if start_shift and not self.open_shift(row["username"]):
            self.conn.execute("INSERT INTO shifts (username, login_at) VALUES (?, ?)", (row["username"], _ts(now)))
        self.conn.commit()
        self._log(row["username"], "login" if start_shift else "verified", row["role"], now)
        return StaffSession(row["username"], row["full_name"], row["role"])

    def logout(self, session: StaffSession, now: datetime | None = None) -> timedelta:
        """End the shift. Returns how long it lasted."""
        now = now or datetime.now()
        shift = self.open_shift(session.username)
        if not shift:
            return timedelta(0)
        self.conn.execute("UPDATE shifts SET logout_at = ?, ended_by = 'logout' WHERE id = ?", (_ts(now), shift["id"]))
        self.conn.commit()
        worked = now - datetime.fromisoformat(shift["login_at"])
        self._log(session.username, "logout", f"{worked}", now)
        return worked

    def close_forgotten_shifts(self, now: datetime | None = None, max_hours: int = 16) -> int:
        """A shift open longer than max_hours was never logged out: flag it (0 h) for the manager."""
        now = now or datetime.now()
        cutoff = _ts(now - timedelta(hours=max_hours))
        rows = self.conn.execute("SELECT id, username, login_at FROM shifts WHERE logout_at IS NULL AND login_at < ?",
                                 (cutoff,)).fetchall()
        for r in rows:
            self.conn.execute("UPDATE shifts SET logout_at = login_at, ended_by = 'missing_logout' WHERE id = ?",
                              (r["id"],))
            self._log(r["username"], "missing_logout", r["login_at"], now)
        self.conn.commit()
        return len(rows)

    def require_menu_role(self, session: StaffSession | None) -> None:
        """Only a manager or team head may change specials. Others are refused and logged."""
        if session is None or not session.can_edit_menu:
            self._log(session.username if session else None, "denied", "change menu")
            raise NotAllowed("Only a manager or team head can change the menu.")

    # -------------------------------------------------------------------- pay
    def pay_report(self, start: date, end: date, by: StaffSession, now: datetime | None = None) -> list[dict]:
        """Hours worked and pay per person for shifts that started between start and end (inclusive)."""
        self._require_manager(by, "pay")
        now = now or datetime.now()
        self.close_forgotten_shifts(now)
        rows = self.conn.execute(
            "SELECT s.username, s.full_name, s.role, s.hourly_rate, sh.login_at, sh.logout_at, sh.ended_by "
            "FROM staff s JOIN shifts sh ON sh.username = s.username "
            "WHERE date(sh.login_at) BETWEEN ? AND ? ORDER BY s.username, sh.login_at",
            (start.isoformat(), end.isoformat())).fetchall()
        report: dict[str, dict] = {}
        for r in rows:
            p = report.setdefault(r["username"], {"username": r["username"], "full_name": r["full_name"],
                                                  "role": r["role"], "rate": r["hourly_rate"], "shifts": 0,
                                                  "minutes": 0, "on_shift": False, "missing_logout": 0})
            p["shifts"] += 1
            if r["ended_by"] == "missing_logout":
                p["missing_logout"] += 1
                continue
            stop = datetime.fromisoformat(r["logout_at"]) if r["logout_at"] else now
            p["on_shift"] = p["on_shift"] or r["logout_at"] is None
            p["minutes"] += int((stop - datetime.fromisoformat(r["login_at"])).total_seconds() // 60)
        for p in report.values():
            p["hours"] = round(p["minutes"] / 60, 2)
            p["pay"] = round(p["minutes"] / 60 * p["rate"], 2)
        return list(report.values())


def period(text: str, today: date | None = None) -> tuple[date, date]:
    """'today', 'week' (Monday to Sunday) or 'YYYY-MM-DD YYYY-MM-DD'."""
    today = today or date.today()
    words = text.split()
    if not words or words[0] == "today":
        return today, today
    if words[0] == "week":
        monday = today - timedelta(days=today.weekday())
        return monday, monday + timedelta(days=6)
    if len(words) == 2:
        return date.fromisoformat(words[0]), date.fromisoformat(words[1])
    raise ValueError("Use: today | week | YYYY-MM-DD YYYY-MM-DD")


def format_pay(report: list[dict], start: date, end: date) -> str:
    if not report:
        return f"💵 No shifts between {start} and {end}."
    lines = [f"💵 Pay report {start} to {end}"]
    for p in report:
        flags = (" (on shift now)" if p["on_shift"] else "") + \
                (f" ⚠️ {p['missing_logout']} missing logout(s), check with them" if p["missing_logout"] else "")
        lines.append(f"  {p['username']:<12} {p['role']:<10} {p['shifts']} shift(s)  "
                     f"{p['minutes'] // 60}h {p['minutes'] % 60:02d}m × ${p['rate']:.2f}/h = ${p['pay']:.2f}{flags}")
    lines.append(f"  {'TOTAL':<12} {'':<10} ${sum(p['pay'] for p in report):.2f}")
    return "\n".join(lines)


def sign_in(db: StaffDB, username: str | None = None, start_shift: bool = True) -> StaffSession:
    """Ask for username and a hidden password (used by the consoles)."""
    username = username or input("Username: ").strip()
    return db.login(username, getpass.getpass("Password: "), start_shift=start_shift)


# ------------------------------------------------------------------- command line
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Staff accounts, shifts and pay (data/staff.db)")
    parser.add_argument("--db", default=str(DEFAULT_STAFF_DB))
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add")
    add.add_argument("username")
    add.add_argument("--role", required=True, choices=ROLES)
    add.add_argument("--name", required=True)
    add.add_argument("--rate", type=float, default=0.0, help="hourly rate in USD")
    for name in ("login", "logout"):
        sub.add_parser(name).add_argument("username")
    sub.add_parser("list")
    pay = sub.add_parser("pay")
    pay.add_argument("period", nargs="*", default=["week"])
    role = sub.add_parser("role")
    role.add_argument("username")
    role.add_argument("role", choices=ROLES)
    rate = sub.add_parser("rate")
    rate.add_argument("username")
    rate.add_argument("rate", type=float)
    sub.add_parser("disable").add_argument("username")
    args = parser.parse_args(argv)

    db = StaffDB(args.db)
    try:
        if args.command == "add":
            manager = None
            if db.count():
                print("A manager must approve new accounts.")
                manager = sign_in(db, start_shift=False)
            password = getpass.getpass(f"New password for {args.username}: ")
            if password != getpass.getpass("Repeat the password: "):
                print("Passwords do not match.")
                return 1
            db.add_staff(args.username, args.name, args.role, password, args.rate, by=manager)
            print(f"✅ Added {args.username} ({args.role}, ${args.rate:.2f}/h)")
        elif args.command == "login":
            s = sign_in(db, args.username)
            print(f"✅ {s.full_name} ({s.role}) logged in, shift started.")
        elif args.command == "logout":
            s = sign_in(db, args.username, start_shift=False)
            worked = db.logout(s)
            minutes = int(worked.total_seconds() // 60)
            print(f"👋 {s.full_name} logged out. Shift: {minutes // 60}h {minutes % 60:02d}m.")
        else:
            manager = sign_in(db, start_shift=False)          # checking pay is not working time
            if args.command == "list":
                for r in db.list_staff(manager):
                    print(f"  {r['username']:<12} {r['role']:<10} ${r['hourly_rate']:.2f}/h  "
                          f"{'active' if r['active'] else 'disabled'}  {r['full_name']}")
            elif args.command == "pay":
                start, end = period(" ".join(args.period))
                print(format_pay(db.pay_report(start, end, manager), start, end))
            elif args.command == "role":
                db.set_role(args.username, args.role, manager)
                print(f"✅ {args.username} is now {args.role}")
            elif args.command == "rate":
                db.set_rate(args.username, args.rate, manager)
                print(f"✅ {args.username} now earns ${args.rate:.2f}/h")
            elif args.command == "disable":
                db.disable(args.username, manager)
                print(f"✅ {args.username} disabled")
    except (LoginError, NotAllowed, ValueError) as exc:
        print(f"⛔ {exc}")
        return 1
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
