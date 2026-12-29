"""Fictional sites, people and inventory. Inserted once, using the local calendar."""

from datetime import date, timedelta
from uuid import uuid4

# These labels are intentionally non-routable. Only broad districts are real.
SITES = [
    ("Juniper House", "Elena Marsh", "Grove Annex, Suite 2B", "Pearl District"),
    ("Northline Dental", "Henry Cole", "Alder Court, Suite 4", "Old Town"),
    ("Atlas Coffee Co.", "Avery Fox", "Morrow Arcade, Unit 7", "Downtown"),
    ("Cedar Park School", "Jo Kwan", "Cedar Hall, East wing", "Goose Hollow"),
    ("Glasshouse Studio", "Mira Diaz", "Canvas Loft, Studio 5", "South Waterfront"),
    (
        "The Harbor Hotel",
        "Anika Perez",
        "Tidewell Lodge, Lower level",
        "Lloyd District",
    ),
    ("Oakhill Apartments", "Luca Bell", "Summit Court, East wing", "Kerns"),
    ("Fieldstone Books", "Jules Allen", "Spruce Atrium, Shop 3", "Buckman"),
    ("Palmer & Finch", "Devi Leigh", "Finch Yard, Bay 6", "Hosford-Abernethy"),
    ("Willow Clinic", "Luis Park", "Willow Pavilion, Suite 10", "Northwest District"),
]
STOCK = [
    ("Run capacitor · 45 μF", "CAP-045", 12),
    ("Brass check valve", "VLV-034", 6),
    ("Carbon filter", "FLT-C10", 8),
    ("Thermostat relay", "RLY-024", 0),
    ("GFCI outlet", "ELE-015", 17),
    ("Pump seal kit", "PMP-022", 4),
    ("Flame sensor", "SNS-004", 2),
    ("Air filter · 16 × 20", "FLT-1620", 24),
    ("Float switch", "SWT-110", 9),
    ("Fan belt", "BLT-032", 0),
]
# time, title, site, technician, status, priority, part, qty, brief
VISITS = [
    (
        "08:30",
        "AC compressor repair",
        0,
        "Maya Chen",
        "Scheduled",
        "Urgent",
        0,
        1,
        "Unit 2B stopped cooling overnight. Check in with the front desk for roof access.",
    ),
    (
        "09:00",
        "Backflow valve inspection",
        1,
        "Noah Reed",
        "In progress",
        "Normal",
        1,
        1,
        "Use the rear entrance before the clinic opens.",
    ),
    (
        "09:45",
        "Water filter replacement",
        2,
        "Eli Torres",
        "Completed",
        "Low",
        2,
        2,
        "Service both machines behind the counter.",
    ),
    (
        "10:30",
        "Thermostat replacement",
        3,
        "Maya Chen",
        "On hold",
        "High",
        3,
        1,
        "Waiting for a 24 V relay. Confirm with the caretaker on arrival.",
    ),
    (
        "11:00",
        "Outlet troubleshooting",
        4,
        "Jordan Bell",
        "In progress",
        "High",
        4,
        2,
        "Inspect outlets by the wash station.",
    ),
    (
        "12:30",
        "Booster pump service",
        5,
        "Noah Reed",
        "Scheduled",
        "Normal",
        5,
        1,
        "Maintenance room is on the lower level.",
    ),
    (
        "13:15",
        "Furnace diagnostics",
        6,
        "Eli Torres",
        "Scheduled",
        "High",
        6,
        1,
        "Intermittent heating in the east wing.",
    ),
    (
        "14:00",
        "HVAC maintenance",
        7,
        "Maya Chen",
        "Scheduled",
        "Normal",
        7,
        3,
        "Change filters in all three zones.",
    ),
    (
        "15:30",
        "Drain line inspection",
        8,
        "Jordan Bell",
        "Scheduled",
        "Low",
        8,
        1,
        "Check the condensate pan before testing.",
    ),
    (
        "16:00",
        "Exhaust fan repair",
        9,
        "",
        "On hold",
        "Normal",
        9,
        1,
        "Replacement belt is on order.",
    ),
]


def seed(conn, owner_id):
    sites, parts = [], []
    for index, (name, contact, site, area) in enumerate(SITES):
        sites.append(str(uuid4()))
        conn.execute(
            """INSERT INTO customers(id,owner_id,name,contact,email,phone,address,area)
               VALUES(?,?,?,?,?,?,?,?)""",
            (
                sites[-1],
                owner_id,
                name,
                contact,
                f"site{index + 1}@portland.example",
                f"+1 503 555 01{index:02d}",
                f"{site}, Portland, OR",
                area,
            ),
        )
    for name, sku, stock in STOCK:
        parts.append(str(uuid4()))
        conn.execute(
            "INSERT INTO parts(id,owner_id,name,sku,stock) VALUES(?,?,?,?,?)",
            (parts[-1], owner_id, name, sku, stock),
        )
    number = 1041
    for offset, indices in [(0, range(10)), (1, [6, 0, 8, 2]), (-1, [5, 1, 3])]:
        day = date.today() + timedelta(days=offset)
        for index in indices:
            at, title, site, technician, status, priority, part, qty, notes = VISITS[
                index
            ]
            job_id = str(uuid4())
            conn.execute(
                """INSERT INTO jobs(id,owner_id,number,title,customer_id,technician,scheduled_at,
                   status,priority,part_id,quantity,notes) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    job_id,
                    owner_id,
                    number,
                    title,
                    sites[site],
                    technician,
                    f"{day}T{at}",
                    status
                    if not offset
                    else "Scheduled"
                    if offset > 0
                    else "Completed",
                    priority,
                    parts[part],
                    qty,
                    notes,
                ),
            )
            if number in (1041, 1044):
                conn.execute(
                    "INSERT INTO synthetic_dispatch(owner_id,job_id,part_id) VALUES(?,?,?)",
                    (owner_id, job_id, parts[part]),
                )
            number += 1
