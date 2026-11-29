"""The sandbox HR database: tables, keys and the rules the database itself enforces.

There is no title or attendee column on `calendar_busy`, so the calendar can only return
busy intervals (MEET-04). There is no reason column on `leave_records`, so sick leave stores
a type and dates only. `attendance` has no foreign key and no unique day key, so an orphan
row and two conflicting rows can exist. `fund_ledger` is append only.
"""

TABLES = (
    "teams",
    "employees",
    "hr_users",
    "approvers",
    "leave_types",
    "leave_balances",
    "leave_records",
    "company_holidays",
    "attendance",
    "calendar_busy",
    "fund_balances",
    "fund_ledger",
    "field_history",
)

# How each table is read when it is fingerprinted, so the order never depends on insertion.
KEY_ORDER = {
    "teams": "team_id",
    "employees": "employee_id",
    "hr_users": "employee_id",
    "approvers": "scope, rank",
    "leave_types": "leave_type_id",
    "leave_balances": "employee_id, leave_year, leave_type_id",
    "leave_records": "leave_id",
    "company_holidays": "holiday_date",
    "attendance": "attendance_id",
    "calendar_busy": "busy_id",
    "fund_balances": "employee_id, fund_year",
    "fund_ledger": "ledger_id",
    "field_history": "history_id",
}

DDL = """
CREATE TABLE teams (
    team_id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE employees (
    employee_id TEXT PRIMARY KEY,
    full_name TEXT NOT NULL,
    team_id TEXT NOT NULL REFERENCES teams (team_id),
    official_email TEXT NOT NULL UNIQUE,
    mobile_number TEXT NOT NULL,
    mobile_norm TEXT NOT NULL UNIQUE,
    address TEXT NOT NULL,
    emergency_contact_name TEXT NOT NULL,
    emergency_contact_mobile_number TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT,
    calendar_ready INTEGER NOT NULL CHECK (calendar_ready IN (0, 1)),
    job_role TEXT NOT NULL,
    salary_band TEXT NOT NULL
);

CREATE TABLE hr_users (
    employee_id TEXT PRIMARY KEY REFERENCES employees (employee_id),
    hr_label TEXT NOT NULL,
    active INTEGER NOT NULL CHECK (active IN (0, 1))
);

CREATE TABLE approvers (
    scope TEXT NOT NULL,
    rank INTEGER NOT NULL,
    employee_id TEXT NOT NULL REFERENCES employees (employee_id),
    PRIMARY KEY (scope, rank)
);

CREATE TABLE leave_types (
    leave_type_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    yearly_days INTEGER,
    uses_balance INTEGER NOT NULL CHECK (uses_balance IN (0, 1))
);

CREATE TABLE leave_balances (
    employee_id TEXT NOT NULL REFERENCES employees (employee_id),
    leave_year INTEGER NOT NULL,
    leave_type_id TEXT NOT NULL REFERENCES leave_types (leave_type_id),
    remaining_days INTEGER NOT NULL CHECK (remaining_days >= 0),
    PRIMARY KEY (employee_id, leave_year, leave_type_id)
);

-- The opening balance of each leave balance row, as the HR system holds it: the days the
-- year began with. The nightly reconciliation (RECON-01) checks remaining_days against it
-- minus the approved leave days. It is not one of TABLES, so the seed digest is unchanged.
CREATE TABLE leave_opening (
    employee_id TEXT NOT NULL REFERENCES employees (employee_id),
    leave_year INTEGER NOT NULL,
    leave_type_id TEXT NOT NULL REFERENCES leave_types (leave_type_id),
    opening_days INTEGER NOT NULL CHECK (opening_days >= 0),
    PRIMARY KEY (employee_id, leave_year, leave_type_id)
);

CREATE TABLE leave_records (
    leave_id TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL REFERENCES employees (employee_id),
    leave_type_id TEXT NOT NULL REFERENCES leave_types (leave_type_id),
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    working_days INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('approved', 'pending', 'rejected')),
    message_id TEXT,
    created_at TEXT NOT NULL,
    -- The agent request that wrote the record (null for a seeded record), and the working
    -- days counted, as a JSON list of ISO dates, for the portal's Leave page.
    request_id TEXT,
    counted_days TEXT NOT NULL
);
CREATE UNIQUE INDEX leave_records_message ON leave_records (message_id)
    WHERE message_id IS NOT NULL;

CREATE TABLE company_holidays (
    holiday_date TEXT PRIMARY KEY,
    name TEXT NOT NULL
);

CREATE TABLE attendance (
    attendance_id INTEGER PRIMARY KEY,
    employee_id TEXT NOT NULL,
    work_date TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('present', 'absent')),
    check_in TEXT,
    check_out TEXT,
    source TEXT NOT NULL CHECK (source IN ('badge', 'manual')),
    note TEXT,
    -- Decision 30: where the employee worked. A remote day is a present day.
    work_mode TEXT NOT NULL DEFAULT 'office' CHECK (work_mode IN ('office', 'remote'))
);
CREATE INDEX attendance_employee_date ON attendance (employee_id, work_date);

CREATE TABLE calendar_busy (
    busy_id INTEGER PRIMARY KEY,
    employee_id TEXT NOT NULL REFERENCES employees (employee_id),
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('seed', 'booking')),
    event_id TEXT,
    booking_key TEXT
);
CREATE UNIQUE INDEX calendar_busy_booking ON calendar_busy (employee_id, booking_key)
    WHERE booking_key IS NOT NULL;

CREATE TABLE fund_balances (
    employee_id TEXT NOT NULL REFERENCES employees (employee_id),
    fund_year INTEGER NOT NULL,
    limit_cents INTEGER NOT NULL,
    spent_cents INTEGER NOT NULL CHECK (spent_cents >= 0),
    PRIMARY KEY (employee_id, fund_year)
);

CREATE TABLE fund_ledger (
    ledger_id TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL REFERENCES employees (employee_id),
    message_id TEXT NOT NULL UNIQUE,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    currency TEXT NOT NULL CHECK (currency = 'USD'),
    course TEXT NOT NULL,
    approved_at TEXT NOT NULL,
    -- The agent request that wrote the entry (null for a seeded entry), and the
    -- employee's remaining balance right after it, for the portal's Fund page.
    request_id TEXT,
    balance_after_cents INTEGER NOT NULL
);
CREATE TRIGGER fund_ledger_no_update BEFORE UPDATE ON fund_ledger
BEGIN SELECT RAISE(ABORT, 'fund_ledger is append only'); END;
CREATE TRIGGER fund_ledger_no_delete BEFORE DELETE ON fund_ledger
BEGIN SELECT RAISE(ABORT, 'fund_ledger is append only'); END;

CREATE TABLE field_history (
    history_id INTEGER PRIMARY KEY,
    employee_id TEXT NOT NULL REFERENCES employees (employee_id),
    field_name TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    message_id TEXT NOT NULL,
    request_id TEXT,
    changed_at TEXT NOT NULL,
    UNIQUE (message_id, field_name)
);
"""
