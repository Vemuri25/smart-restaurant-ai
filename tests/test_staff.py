"""Staff accounts in the separate staff database: login / logout, roles, lockout and pay."""

from datetime import date, datetime, timedelta

import pytest

from app.staff import LoginError, NotAllowed, StaffDB, format_pay, period

DAY = datetime(2026, 12, 26, 17, 0)          # a Saturday


@pytest.fixture
def db():
    d = StaffDB(None)                           # in memory
    d.add_staff("charan", "Charan Vemuri", "manager", "manager-pass-1", 25.0)
    boss = d.login("charan", "manager-pass-1", DAY)
    d.add_staff("priya", "Priya Rao", "team_head", "teamhead-pass-1", 20.0, by=boss)
    d.add_staff("sam", "Sam Lee", "waiter", "waiter-pass-1", 15.0, by=boss)
    d.logout(boss, DAY)
    return d


def boss_session(db):
    return db.login("charan", "manager-pass-1", DAY, start_shift=False)


def test_staff_live_in_their_own_database_file(tmp_path):
    path = tmp_path / "staff.db"
    d = StaffDB(path)
    d.add_staff("charan", "Charan Vemuri", "manager", "manager-pass-1", 25)
    d.close()
    assert StaffDB(path).count() == 1                                   # reloads in a fresh connection


def test_passwords_are_stored_only_as_salted_hashes(db):
    rows = db.conn.execute("SELECT pw_hash, salt FROM staff").fetchall()
    assert all("pass" not in r["pw_hash"] for r in rows)
    assert len({r["salt"] for r in rows}) == 3                         # a different salt per person


def test_first_account_must_be_a_manager():
    with pytest.raises(ValueError, match="first account"):
        StaffDB(None).add_staff("sam", "Sam", "waiter", "waiter-pass-1")


def test_only_a_manager_can_add_staff(db):
    priya = db.login("priya", "teamhead-pass-1", DAY)
    with pytest.raises(NotAllowed):
        db.add_staff("ali", "Ali", "chef", "chef-pass-12", 14, by=priya)
    with pytest.raises(NotAllowed):
        db.add_staff("ali", "Ali", "chef", "chef-pass-12", 14, by=None)


def test_wrong_password_gives_the_same_message_as_unknown_user(db):
    with pytest.raises(LoginError, match="Invalid username or password"):
        db.login("sam", "wrong-password", DAY)
    with pytest.raises(LoginError, match="Invalid username or password"):
        db.login("nobody", "whatever-123", DAY)


def test_three_wrong_passwords_lock_the_account_for_five_minutes(db):
    for _ in range(2):
        with pytest.raises(LoginError):
            db.login("sam", "nope-nope", DAY)
    with pytest.raises(LoginError, match="locked for 5 minutes"):
        db.login("sam", "nope-nope", DAY)
    with pytest.raises(LoginError, match="Try again after"):
        db.login("sam", "waiter-pass-1", DAY + timedelta(minutes=2))   # even the right password
    assert db.login("sam", "waiter-pass-1", DAY + timedelta(minutes=6)).role == "waiter"


def test_disabled_account_cannot_log_in(db):
    db.disable("sam", boss_session(db))
    with pytest.raises(LoginError, match="disabled"):
        db.login("sam", "waiter-pass-1", DAY)


def test_only_manager_and_team_head_may_change_the_menu(db):
    for user, pw in (("charan", "manager-pass-1"), ("priya", "teamhead-pass-1")):
        db.require_menu_role(db.login(user, pw, DAY))                  # no error
    sam = db.login("sam", "waiter-pass-1", DAY)
    with pytest.raises(NotAllowed, match="manager or team head"):
        db.require_menu_role(sam)
    assert any(e["event"] == "denied" and e["username"] == "sam" for e in db.events())


def test_login_and_logout_record_the_shift(db):
    sam = db.login("sam", "waiter-pass-1", DAY)
    worked = db.logout(sam, DAY + timedelta(hours=6, minutes=15))
    assert worked == timedelta(hours=6, minutes=15)
    assert [e["event"] for e in db.events("sam")][-2:] == ["login", "logout"]


def test_logging_in_twice_does_not_start_a_second_shift(db):
    db.login("sam", "waiter-pass-1", DAY)
    db.login("sam", "waiter-pass-1", DAY + timedelta(hours=1))
    assert db.conn.execute("SELECT COUNT(*) FROM shifts WHERE username='sam'").fetchone()[0] == 1


def test_pay_is_hours_times_rate(db):
    sam = db.login("sam", "waiter-pass-1", DAY)
    db.logout(sam, DAY + timedelta(hours=6))                           # 6h x $15
    priya = db.login("priya", "teamhead-pass-1", DAY)
    db.logout(priya, DAY + timedelta(hours=4, minutes=30))            # 4.5h x $20
    report = {p["username"]: p for p in db.pay_report(DAY.date(), DAY.date(), boss_session(db))}
    assert report["sam"]["pay"] == 90.0 and report["priya"]["pay"] == 90.0
    text = format_pay(list(report.values()), DAY.date(), DAY.date())
    assert "6h 00m × $15.00/h = $90.00" in text


def test_only_the_manager_can_see_pay(db):
    priya = db.login("priya", "teamhead-pass-1", DAY)
    with pytest.raises(NotAllowed):
        db.pay_report(DAY.date(), DAY.date(), priya)


def test_forgotten_logout_is_flagged_not_paid(db):
    db.login("sam", "waiter-pass-1", DAY)                              # never logs out
    later = DAY + timedelta(hours=20)
    report = db.pay_report(DAY.date(), later.date(), boss_session(db), now=later)
    sam = next(p for p in report if p["username"] == "sam")
    assert sam["pay"] == 0 and sam["missing_logout"] == 1


def test_rate_and_role_changes_are_manager_only_and_logged(db):
    boss = boss_session(db)
    db.set_rate("sam", 16.5, boss)
    db.set_role("sam", "team_head", boss)
    assert db.login("sam", "waiter-pass-1", DAY).can_edit_menu
    assert {"hourly_rate_changed", "role_changed"} <= {e["event"] for e in db.events("charan")}


def test_pay_periods():
    sat = date(2026, 12, 26)
    assert period("today", sat) == (sat, sat)
    assert period("week", sat) == (date(2026, 12, 21), date(2026, 12, 27))
    assert period("2026-12-01 2026-12-15", sat) == (date(2026, 12, 1), date(2026, 12, 15))


def test_checking_identity_for_admin_work_does_not_start_a_shift(db):
    boss_session(db)
    assert db.open_shift("charan") is None
    assert db.events("charan")[-1]["event"] == "verified"
