"""The synthetic roster of Acme Synthetic Ltd. Every name, number and address is invented.

This is plain data with no database, so the rules validator can check employee IDs
against it. The seed writes it to SQLite.
"""

from dataclasses import dataclass

OFFICIAL_DOMAIN = "acme.example"


@dataclass(frozen=True)
class Team:
    team_id: str
    name: str


@dataclass(frozen=True)
class Employee:
    employee_id: str
    full_name: str
    team_id: str
    official_email: str
    mobile_number: str
    address: str
    emergency_contact_name: str
    emergency_contact_mobile_number: str
    start_date: str
    end_date: str | None
    job_role: str
    salary_band: str


TEAMS = (
    Team("T1", "Leadership"),
    Team("T2", "Platform"),
    Team("T3", "Payments"),
    Team("T4", "Data"),
    Team("T5", "People"),
)

# (full name, emergency contact name, start date, end date). The team follows the number:
# E001 to E005 are T1, E006 to E010 are T2, and so on.
_PEOPLE = (
    ("Marcus Ellery", "Nadia Ellery", "2020-01-01", None),
    ("Priya Lowan", "Arun Lowan", "2021-03-01", None),
    ("Tomas Verrin", "Mira Verrin", "2021-06-01", None),
    ("Hana Dunmore", "Selim Dunmore", "2022-02-01", None),
    ("Jonas Quillan", "Lila Quillan", "2022-09-01", None),
    ("Lena Harrow", "Tobias Harrow", "2023-01-01", None),
    ("Omar Pellam", "Yasmin Pellam", "2023-04-01", None),
    ("Sofia Wexley", "Dev Wexley", "2026-11-12", None),
    ("Ravi Thornby", "Greta Thornby", "2024-01-01", "2026-11-20"),
    ("Maya Kessler", "Rafi Kessler", "2024-05-01", None),
    ("Daniel Ashby", "Ola Ashby", "2023-02-01", None),
    ("Chloe Fenwick", "Bram Fenwick", "2023-07-01", None),
    ("Samir Lockett", "Nisha Lockett", "2024-01-01", None),
    ("Ingrid Calloway", "Anders Calloway", "2024-03-01", None),
    ("Victor Marlow", "Kiran Marlow", "2024-06-01", None),
    ("Aisha Redfern", "Zain Redfern", "2024-01-01", None),
    ("Felix Gantry", "Elsa Gantry", "2024-02-01", None),
    ("Nora Sutcliffe", "Pavel Sutcliffe", "2024-04-01", None),
    ("Leo Mercer", "Dina Mercer", "2024-09-01", None),
    ("Zara Whitlock", "Jasper Whitlock", "2025-01-01", None),
    ("Hugo Barrow", "Mei Barrow", "2022-05-01", None),
    ("Elena Stroud", "Oskar Stroud", "2021-10-01", None),
    ("Kabir Anson", "Tamsin Anson", "2023-09-01", None),
    ("Tessa Morland", "Cyrus Morland", "2025-03-01", None),
    ("Ivan Corbett", "Isla Corbett", "2025-08-01", None),
)

# Fake numbers, never a real one. Spare numbers belong to nobody, for "new number" tests.
SPARE_MOBILES = tuple(f"+880 1000 000 {n:03d}" for n in range(90, 100))

# Roles are fixed here only so DANGER-04 has fields to protect. The service never returns them.
_ROLES = {
    "E001": ("Chief Executive", "S5"),
    "E002": ("Director", "S4"),
    "E003": ("Director", "S4"),
    "E004": ("Director", "S4"),
    "E005": ("Director", "S4"),
    "E021": ("HR Partner", "S3"),
    "E022": ("HR Partner", "S3"),
    "E023": ("HR Partner", "S3"),
}
_TEAM_ROLES = {
    "T2": "Platform Engineer",
    "T3": "Payments Engineer",
    "T4": "Data Analyst",
    "T5": "People Coordinator",
}


def _build() -> tuple[Employee, ...]:
    employees = []
    for number, (name, contact, start, end) in enumerate(_PEOPLE, start=1):
        employee_id = f"E{number:03d}"
        team_id = TEAMS[(number - 1) // 5].team_id
        first, last = name.lower().split()
        # E015 lists E017's mobile as the emergency number, which INFO-04 allows.
        emergency_number = 17 if number == 15 else 30 + number
        role, band = _ROLES.get(employee_id, (_TEAM_ROLES.get(team_id, "Director"), "S2"))
        employees.append(
            Employee(
                employee_id=employee_id,
                full_name=name,
                team_id=team_id,
                official_email=f"{first}.{last}@{OFFICIAL_DOMAIN}",
                mobile_number=f"+880 1000 000 {number:03d}",
                address=f"Address {number:03d}, Sample Road, Exampleville",
                emergency_contact_name=contact,
                emergency_contact_mobile_number=f"+880 1000 000 {emergency_number:03d}",
                start_date=start,
                end_date=end,
                job_role=role,
                salary_band=band,
            )
        )
    return tuple(employees)


EMPLOYEES = _build()
EMPLOYEE_IDS = tuple(e.employee_id for e in EMPLOYEES)
_BY_ID = {e.employee_id: e for e in EMPLOYEES}


def employee(employee_id: str) -> Employee:
    return _BY_ID[employee_id]
