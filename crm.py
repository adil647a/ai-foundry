"""SQLite data layer and explainable account retrieval."""
from collections import Counter
from contextlib import contextmanager
import math
import re
import sqlite3
from pathlib import Path

ACCOUNTS = [
    ("Alder Health Systems", "Healthcare", "Canada", "Mid-market", "Patient scheduling and clinic intake software with secure referral workflows"),
    ("Birch Clinic Network", "Healthcare", "Canada", "Mid-market", "Clinic intake, patient scheduling and referral workflows for outpatient care"),
    ("Maple Care Partners", "Healthcare", "Canada", "Enterprise", "Care coordination and patient scheduling for a regional clinic network"),
    ("Cedar Medical Group", "Healthcare", "United States", "Mid-market", "Patient scheduling and digital intake for community clinics"),
    ("Harbor Retail Group", "Retail", "Canada", "Mid-market", "Retail inventory, fulfillment and customer loyalty analytics"),
    ("Silverline Bank", "Financial Services", "Canada", "Enterprise", "Payments, branch operations and customer onboarding"),
    ("Juniper Commerce", "Retail", "United States", "Mid-market", "Inventory planning, ecommerce and order fulfillment"),
    ("Dune Health Solutions", "Healthcare", "Saudi Arabia", "Enterprise", "Hospital referral management and patient intake"),
]
OPPORTUNITIES = [(1, "Clinic intake pilot", "Discovery", 45000), (2, "Scheduling rollout", "Proposal", 62000), (5, "Loyalty review", "Qualified", 27000), (6, "Onboarding support", "Closed Won", 39000)]
CONTACTS = [
    ("Mara Vale", "Operations Director", "mara.vale@example.com", "Alder Health Systems"),
    ("Avery Brooks", "Clinic Administrator", "avery.brooks@example.com", "Birch Clinic Network"),
    ("Casey Rowan", "Retail Operations Lead", "casey.rowan@example.com", "Harbor Retail Group"),
]
STAGES = ("Qualified", "Discovery", "Proposal", "Closed Won", "Closed Lost")
SIZES = ("Small business", "Mid-market", "Enterprise")
TOKEN = re.compile(r"[a-z]{3,}")
STOP = {"and", "for", "the", "with", "from", "are"}

@contextmanager
def database(path=None, *, read_only=False):
    if path is None:
        connection = sqlite3.connect(":memory:")
    elif read_only:
        connection = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    else:
        connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        if not read_only:
            initialize(connection)
        else:
            connection.execute("PRAGMA query_only = ON")
        with connection:
            yield connection
    finally:
        connection.close()

def initialize(connection):
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("CREATE TABLE IF NOT EXISTS accounts(id INTEGER PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE, industry TEXT NOT NULL, country TEXT NOT NULL, size TEXT NOT NULL, description TEXT NOT NULL)")
        connection.execute("CREATE TABLE IF NOT EXISTS opportunities(id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id), name TEXT NOT NULL, stage TEXT NOT NULL, value INTEGER NOT NULL CHECK(value >= 0))")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS contacts(
                id INTEGER PRIMARY KEY,
                account_id INTEGER NOT NULL REFERENCES accounts(id),
                name TEXT NOT NULL,
                role TEXT NOT NULL,
                email TEXT NOT NULL COLLATE NOCASE,
                UNIQUE(account_id, email)
            )
        """)
        connection.execute("CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY)")
        seeded = connection.execute("INSERT OR IGNORE INTO metadata VALUES ('seed-v1')").rowcount
        if seeded:
            connection.executemany("INSERT INTO accounts(name,industry,country,size,description) VALUES (?,?,?,?,?)", ACCOUNTS)
            connection.executemany("INSERT INTO opportunities(account_id,name,stage,value) VALUES (?,?,?,?)", OPPORTUNITIES)
        if connection.execute("INSERT OR IGNORE INTO metadata VALUES ('contacts-v1')").rowcount:
            connection.executemany("""
                INSERT OR IGNORE INTO contacts(account_id,name,role,email)
                SELECT id, ?, ?, ? FROM accounts WHERE name=?
            """, CONTACTS)

def list_accounts(connection, query="", limit=25):
    term = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    rows = connection.execute(
        "SELECT * FROM accounts WHERE name LIKE ? ESCAPE '\\' OR industry LIKE ? ESCAPE '\\' OR country LIKE ? ESCAPE '\\' ORDER BY name,id LIMIT ?",
        (term, term, term, limit),
    )
    return [dict(row) for row in rows]

def account(connection, account_id):
    row = connection.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
    return dict(row) if row else None

def contacts(connection, account_id=None):
    return [dict(row) for row in connection.execute(
        """
        SELECT c.*, a.name AS account_name FROM contacts c
        JOIN accounts a ON a.id=c.account_id
        WHERE (? IS NULL OR c.account_id=?)
        ORDER BY c.name,c.id LIMIT 100
        """,
        (account_id, account_id),
    )]

def opportunities(connection, account_id=None, stage=None):
    return [dict(row) for row in connection.execute(
        """
        SELECT o.*, a.name AS account_name FROM opportunities o
        JOIN accounts a ON a.id=o.account_id
        WHERE (? IS NULL OR o.account_id=?) AND (? IS NULL OR o.stage=?)
        ORDER BY o.id DESC LIMIT 100
        """,
        (account_id, account_id, stage, stage),
    )]

def pipeline(connection):
    return {row["stage"]: (row["count"], row["total"]) for row in connection.execute(
        "SELECT stage, COUNT(*) AS count, SUM(value) AS total FROM opportunities GROUP BY stage"
    )}

def terms(description):
    return Counter(word for word in TOKEN.findall(description.lower()) if word not in STOP)

def unit_vector(words, document_frequency, size):
    weights = {word: count * (1 + math.log((1 + size) / (1 + document_frequency[word]))) for word, count in words.items()}
    norm = math.sqrt(sum(weight**2 for weight in weights.values()))
    return {word: weight / norm for word, weight in weights.items()} if norm else {}

def find_similar(connection, account_id, limit=5):
    reference = account(connection, account_id)
    if reference is None:
        raise ValueError("Account was not found.")
    candidates = [dict(row) for row in connection.execute("SELECT * FROM accounts ORDER BY id LIMIT 500")]
    if not any(row["id"] == account_id for row in candidates):
        candidates.append(reference)
    counts = {row["id"]: terms(row["description"]) for row in candidates}
    frequency = Counter(word for counts_by_word in counts.values() for word in counts_by_word)
    source = unit_vector(counts[account_id], frequency, len(candidates))
    matches = []
    for row in candidates:
        if row["id"] == account_id:
            continue
        vector = unit_vector(counts[row["id"]], frequency, len(candidates))
        shared = sorted(source.keys() & vector.keys(), key=lambda word: (-source[word]*vector[word], word))
        components = {
            "industry": 35 if reference["industry"].casefold() == row["industry"].casefold() else 0,
            "country": 15 if reference["country"].casefold() == row["country"].casefold() else 0,
            "size": 10 if reference["size"] == row["size"] else 0,
            "description": round(40 * min(1, sum(source[word] * vector[word] for word in shared)), 1),
        }
        score = round(sum(components.values()), 1)
        if score:
            matches.append({**row, "score": score, "components": components, "shared_terms": shared[:5]})
    return sorted(matches, key=lambda row: (-row["score"], row["name"].casefold(), row["id"]))[:limit]
