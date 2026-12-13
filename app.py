"""CRM-Foundry. Run directly for a local editable workspace."""
from html import escape
from pathlib import Path
import re
from secrets import compare_digest, token_urlsafe
import sqlite3
from urllib.parse import parse_qs, urlsplit
from wsgiref.simple_server import make_server

from crm import SIZES, STAGES, account, contacts, database, find_similar, list_accounts, opportunities, pipeline

STYLE = Path(__file__).with_name("styles.css")
ACCOUNT_PATH = re.compile(r"/accounts/([0-9]{1,9})(/edit)?\Z")
STAGE_PATH = re.compile(r"/opportunities/([0-9]{1,9})/stage\Z")
EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+\Z")
LOCAL_HOST = re.compile(r"(?:localhost|127\.0\.0\.1)(?::[0-9]{1,5})?\Z")
CLOSED_STAGES = {"Closed Won", "Closed Lost"}


def esc(value):
    return escape(str(value), quote=True)


def money(value):
    return f"CAD ${value:,}"


def input_field(label, name, value="", *, kind="text", maximum=100):
    return f'<label>{label}<input required type="{kind}" name="{name}" maxlength="{maximum}" value="{esc(value)}"></label>'


def options(items, selected=None):
    return "".join(
        f'<option value="{esc(value)}"{" selected" if str(value) == str(selected) else ""}>{esc(label)}</option>'
        for value, label in items
    )


def choices(values, selected=None):
    return options(((value, value) for value in values), selected)


def table(caption, headings, rows, empty):
    header = "".join(f'<th scope="col">{heading}</th>' for heading in headings)
    contents = "".join(rows) or f'<tr><td colspan="{len(headings)}">{empty}</td></tr>'
    return f'<div class="scroll" tabindex="0"><table><caption>{caption}</caption><thead><tr>{header}</tr></thead><tbody>{contents}</tbody></table></div>'


def parse_form(env, token):
    try:
        length = int(env.get("CONTENT_LENGTH") or "0")
        media_type = env.get("CONTENT_TYPE", "").partition(";")[0].strip().lower()
        if not 0 < length <= 8192 or media_type != "application/x-www-form-urlencoded":
            raise ValueError
        raw = env["wsgi.input"].read(length).decode("utf-8")
        form = parse_qs(raw, keep_blank_values=True, max_num_fields=12)
        origin = env.get("HTTP_ORIGIN")
        if origin:
            source = urlsplit(origin)
            if source.scheme != env.get("wsgi.url_scheme") or source.netloc.lower() != env.get("HTTP_HOST", "").lower():
                raise PermissionError
    except ValueError:
        raise ValueError("The form could not be read. Please try again.") from None
    data = {key: values[0].strip() for key, values in form.items()}
    if not compare_digest(data.get("csrf", "").encode(), token.encode()):
        raise PermissionError
    return data


def create_app(data_path=None, *, writable=False):
    if writable and not data_path:
        raise ValueError("Local write mode requires a database path.")
    token = token_urlsafe(32)
    stylesheet = STYLE.read_text(encoding="utf-8")

    def application(env, start_response):
        base = env.get("SCRIPT_NAME", "").rstrip("/")
        path = env.get("PATH_INFO", "") or "/"
        method = env.get("REQUEST_METHOD", "GET")
        raw_query = env.get("QUERY_STRING", "")
        try:
            query = {k: v[0] for k, v in parse_qs(raw_query[:2048], max_num_fields=12).items()}
        except ValueError:
            query = {}
        account_route = ACCOUNT_PATH.fullmatch(path)
        stage_route = STAGE_PATH.fullmatch(path)
        write_route = path in {"/accounts/new", "/contacts/new", "/opportunities/new"} or stage_route or (
            account_route and account_route[2]
        )

        def url(route):
            return esc(base + route)

        def send(status, body="", media="text/html; charset=utf-8", extra=()):
            payload = body.encode("utf-8")
            start_response(status, [
                ("Content-Type", media), ("Content-Length", str(len(payload))),
                ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                ("Content-Security-Policy", "default-src 'none'; style-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"),
                ("Cache-Control", "no-store"), *extra,
            ])
            return [b"" if method == "HEAD" else payload]

        def go(route):
            return send("303 See Other", extra=[("Location", base + route)])

        def link(route, label, cls="button"):
            return f'<a class="{cls}" href="{url(route)}">{esc(label)}</a>'

        def layout(title, body, status="200 OK"):
            links = [("/", "Overview"), ("/accounts", "Accounts"), ("/contacts", "Contacts"), ("/opportunities", "Pipeline"), ("/match", "Account matching"), ("/integration", "MCP")]
            nav = []
            for route, label in links:
                current = path == route or (route != "/" and path.startswith(route + "/"))
                shown = ' aria-current="page"' if current else ""
                nav.append(f'<a href="{url(route)}"{shown}>{label}</a>')
            mode = "Local workspace" if writable else "Read-only demo"
            return send(status, f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} | CRM-Foundry</title><link rel="stylesheet" href="{url('/styles.css')}"></head>
<body><a class="skip" href="#main">Skip to content</a><header><div class="top">
<a class="brand" href="{url('/')}"><span aria-hidden="true">CF</span> CRM-Foundry</a>
<nav aria-label="Main navigation">{"".join(nav)}</nav>
</div></header><main id="main"><div class="mode">{mode}</div>{body}</main>
<footer><strong>CRM-Foundry</strong><span>AI Foundry portfolio · Synthetic sample records · CAD</span></footer></body></html>""")

        def missing():
            return layout("Page not found", f'<h1>Page not found</h1><p>{link("/", "Return to overview")}</p>', "404 Not Found")

        def form_page(title, fields, values, error="", button="Save"):
            feedback = f'<p class="error" role="alert">{esc(error)}</p>' if error else ""
            form = f'<form class="editor" method="post" action="{url(path)}"><input type="hidden" name="csrf" value="{token}">{fields(values)}<button>{button}</button></form>'
            return layout(title, f'<h1>{title}</h1><section class="panel">{feedback}{form}</section>', "400 Bad Request" if error else "200 OK")

        def account_link(account_id, name):
            return f'<a href="{url(f"/accounts/{account_id}")}">{esc(name)}</a>'

        def opp_table(rows, editable=False):
            headings = ["Opportunity", "Account", "Stage", "Value"]
            if editable:
                headings.append("Action")
            cells = []
            for row in rows:
                stage_url = "/opportunities/{id}/stage".format(id=row["id"])
                action = f'<td>{link(stage_url, "Update stage", "text-action")}</td>' if editable else ""
                cells.append(f'<tr><td>{esc(row["name"])}</td><td>{account_link(row["account_id"], row["account_name"])}</td><td>{esc(row["stage"])}</td><td class="amount">{money(row["value"])}</td>{action}</tr>')
            return table("Opportunity records", headings, cells, "No opportunities match this view.")

        def contact_table(rows):
            return table("Contact records", ["Name", "Account", "Role", "Email"], (
                f'<tr><td>{esc(row["name"])}</td><td>{account_link(row["account_id"], row["account_name"])}</td><td>{esc(row["role"])}</td><td>{esc(row["email"])}</td></tr>'
                for row in rows
            ), "No contacts match this view.")

        if writable and not LOCAL_HOST.fullmatch(env.get("HTTP_HOST", "").lower()):
            return send("403 Forbidden", "Open CRM-Foundry using its localhost address.", "text/plain; charset=utf-8")
        if method not in {"GET", "HEAD", "POST"} or (method == "POST" and not (writable and write_route)):
            allow = "GET, HEAD, POST" if writable and write_route else "GET, HEAD"
            return send("405 Method Not Allowed", "This operation is unavailable.", "text/plain; charset=utf-8", [("Allow", allow)])
        if path == "/styles.css":
            return send("200 OK", stylesheet, "text/css; charset=utf-8")

        with database(data_path) as connection:
            if path == "/healthz":
                connection.execute("SELECT 1 FROM accounts LIMIT 1").fetchone()
                return send("200 OK", '{"status":"ok"}', "application/json")

            if path == "/":
                summary = pipeline(connection)
                open_value = sum(value for stage, (_, value) in summary.items() if stage not in CLOSED_STAGES)
                won = summary.get("Closed Won", (0, 0))[1]
                totals = [
                    ("Accounts", connection.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]),
                    ("Contacts", connection.execute("SELECT COUNT(*) FROM contacts").fetchone()[0]),
                    ("Open pipeline", money(open_value)),
                    ("Closed won", money(won)),
                ]
                cards = "".join(f'<div class="card"><small>{label}</small><strong>{value}</strong></div>' for label, value in totals)
                hero = f'<section class="hero"><h1>CRM-Foundry</h1><p>Track accounts, contacts, and sales opportunities in one workspace. Find similar accounts and see the signals behind each result.</p><div class="subnav">{link("/opportunities", "View pipeline")}{link("/match?account_id=1", "Try account matching", "button outline")}</div></section>'
                return layout("Overview", f'{hero}<section class="cards" aria-label="CRM metrics">{cards}</section><section class="panel">{opp_table(opportunities(connection))}</section>')

            if path == "/accounts":
                term = query.get("q", "")[:80]
                records = list_accounts(connection, term, 100)
                rows = (
                    f'<tr><td>{account_link(r["id"], r["name"])}</td><td>{esc(r["industry"])}</td><td>{esc(r["country"])}</td><td>{esc(r["size"])}</td></tr>'
                    for r in records
                )
                add = link("/accounts/new", "New account") if writable else ""
                search = f'<form class="filters" method="get" action="{url(path)}"><label>Search by name, industry or country<input name="q" value="{esc(term)}" maxlength="80"></label><button>Search</button>{add}</form>'
                return layout("Accounts", f'<h1>Accounts</h1><section class="panel">{search}{table("Account records", ["Name","Industry","Country","Size"], rows, "No accounts match this search.")}</section>')

            record = account(connection, int(account_route[1])) if account_route else None
            if path == "/accounts/new" or (account_route and account_route[2]):
                if not writable or (account_route and not record):
                    return missing()
                values = record or {}
                title = "Edit account" if record else "New account"
                data = values
                error = ""
                if method == "POST":
                    try:
                        data = parse_form(env, token)
                        fields = tuple(data.get(key, "") for key in ("name", "industry", "country", "size", "description"))
                        if not all(fields) or any(len(v) > 100 for v in fields[:3]) or fields[3] not in SIZES or len(fields[4]) > 400:
                            raise ValueError("Complete all fields and keep the description within 400 characters.")
                        if record:
                            connection.execute("UPDATE accounts SET name=?,industry=?,country=?,size=?,description=? WHERE id=?", (*fields, record["id"]))
                            key = record["id"]
                        else:
                            key = connection.execute("INSERT INTO accounts(name,industry,country,size,description) VALUES(?,?,?,?,?)", fields).lastrowid
                        return go(f"/accounts/{key}")
                    except PermissionError:
                        return layout("Forbidden", "<h1>Form verification failed</h1>", "403 Forbidden")
                    except (ValueError, sqlite3.IntegrityError) as problem:
                        error = "An account with this name already exists." if isinstance(problem, sqlite3.IntegrityError) else str(problem)

                def account_fields(v):
                    return (
                        input_field("Account name", "name", v.get("name", ""))
                        + input_field("Industry", "industry", v.get("industry", ""))
                        + input_field("Country", "country", v.get("country", ""))
                        + f'<label>Size<select name="size">{choices(SIZES, v.get("size"))}</select></label>'
                        + f'<label>Description<textarea name="description" maxlength="400" rows="4" required>{esc(v.get("description", ""))}</textarea></label>'
                    )
                return form_page(title, account_fields, data, error, "Save account")

            if record:
                key = record["id"]
                actions = link(f"/match?account_id={key}", "Find similar accounts")
                if writable:
                    actions += link(f"/accounts/{key}/edit", "Edit account", "button secondary-button")
                    actions += link(f"/contacts/new?account_id={key}", "New contact", "button secondary-button")
                    actions += link(f"/opportunities/new?account_id={key}", "New opportunity", "button secondary-button")
                summary = f'<p class="secondary">{esc(record["industry"])} / {esc(record["country"])} / {esc(record["size"])}</p><p>{esc(record["description"])}</p>'
                return layout(record["name"], f'<h1>{esc(record["name"])}</h1><section class="panel">{summary}<div class="subnav">{actions}</div></section><section class="panel">{contact_table(contacts(connection,key))}</section><section class="panel">{opp_table(opportunities(connection,key), writable)}</section>')

            if path == "/contacts":
                add = link("/contacts/new", "New contact") if writable else ""
                return layout("Contacts", f'<h1>Contacts</h1><section class="panel">{add}{contact_table(contacts(connection))}</section>')

            if path == "/opportunities":
                stats = pipeline(connection)
                stage = query.get("stage")
                if stage not in STAGES:
                    stage = None
                largest = max((amount for _, amount in stats.values()), default=0) or 1
                metrics = []
                for item in STAGES:
                    count, value = stats.get(item, (0, 0))
                    label = f"{item}, {money(value)}"
                    metrics.append(f'<div class="card"><small>{item} · {count} records</small><strong>{money(value)}</strong><meter min="0" max="{largest}" value="{value}" aria-label="{label}"></meter></div>')
                add = link("/opportunities/new", "New opportunity") if writable else ""
                select = options([("", "All stages"), *((item,item) for item in STAGES)], stage or "")
                filters = f'<form class="filters" method="get" action="{url(path)}"><label>Filter by stage<select name="stage">{select}</select></label><button>Apply filter</button>{add}</form>'
                return layout("Sales pipeline", f'<h1>Sales pipeline</h1><section class="cards" aria-label="Stage totals">{"".join(metrics)}</section><section class="panel">{filters}{opp_table(opportunities(connection,stage=stage), writable)}</section>')

            if path in {"/contacts/new", "/opportunities/new"} and writable:
                is_contact = path == "/contacts/new"
                data = {"account_id": query.get("account_id", "")}
                error = ""
                if method == "POST":
                    try:
                        data = parse_form(env, token)
                        key = int(data.get("account_id", "0"))
                        name = data.get("name", "")
                        if not account(connection, key) or not name or len(name) > 100:
                            raise ValueError("Choose an existing account and enter a name of up to 100 characters.")
                        if is_contact:
                            role, email = data.get("role",""), data.get("email","")
                            if not role or len(role) > 100 or len(email) > 160 or not EMAIL.fullmatch(email):
                                raise ValueError("Enter a role and a valid email address.")
                            connection.execute("INSERT INTO contacts(account_id,name,role,email) VALUES(?,?,?,?)", (key,name,role,email))
                            return go(f"/accounts/{key}")
                        stage = data.get("stage")
                        raw_value = data.get("value","")
                        if stage not in STAGES or not raw_value.isascii() or not raw_value.isdigit() or len(raw_value) > 8 or int(raw_value) > 10_000_000:
                            raise ValueError("Choose a stage and enter a whole CAD value from 0 to 10,000,000.")
                        connection.execute("INSERT INTO opportunities(account_id,name,stage,value) VALUES(?,?,?,?)", (key,name,stage,int(raw_value)))
                        return go("/opportunities")
                    except PermissionError:
                        return layout("Forbidden", "<h1>Form verification failed</h1>", "403 Forbidden")
                    except (ValueError, OverflowError, sqlite3.IntegrityError) as problem:
                        error = "That email is already on this account." if isinstance(problem, sqlite3.IntegrityError) else str(problem) or "Enter valid record details."

                def new_fields(v):
                    accounts = options(((item["id"], item["name"]) for item in list_accounts(connection, limit=500)), v.get("account_id"))
                    fields = f'<label>Account<select required name="account_id"><option value="">Choose an account</option>{accounts}</select></label>'
                    if is_contact:
                        return fields + input_field("Contact name", "name", v.get("name", "")) + input_field("Role", "role", v.get("role", "")) + input_field("Email", "email", v.get("email", ""), kind="email", maximum=160)
                    return fields + input_field("Opportunity name", "name", v.get("name", "")) + f'<label>Stage<select name="stage">{choices(STAGES,v.get("stage"))}</select></label><label>Value (CAD)<input required type="number" name="value" min="0" max="10000000" step="1" value="{esc(v.get("value", ""))}"></label>'
                label = "contact" if is_contact else "opportunity"
                return form_page(f"New {label}", new_fields, data, error, f"Save {label}")

            if stage_route and writable:
                key = int(stage_route[1])
                item = connection.execute("SELECT name,stage FROM opportunities WHERE id=?", (key,)).fetchone()
                if not item:
                    return missing()
                error = ""
                data = {"stage": item["stage"]}
                if method == "POST":
                    try:
                        data = parse_form(env, token)
                        if data.get("stage") not in STAGES:
                            raise ValueError("Choose a valid stage.")
                        connection.execute("UPDATE opportunities SET stage=? WHERE id=?", (data["stage"],key))
                        return go("/opportunities")
                    except PermissionError:
                        return layout("Forbidden", "<h1>Form verification failed</h1>", "403 Forbidden")
                    except ValueError as problem:
                        error = str(problem)

                def stage_fields(v):
                    return f'<p>{esc(item["name"])}</p><label>Stage<select name="stage">{choices(STAGES,v.get("stage"))}</select></label>'
                return form_page("Update opportunity stage", stage_fields, data, error, "Save stage")

            if path == "/match":
                selection = query.get("account_id", "1")
                try:
                    key = int(selection) if 0 < len(selection) <= 9 else 0
                    source = account(connection, key)
                    matches = find_similar(connection, key)
                except ValueError:
                    return layout("Account not found", f'<h1>Account not found</h1><p>{link("/match", "Choose an account")}</p>', "404 Not Found")
                accounts = options(((r["id"],r["name"]) for r in list_accounts(connection,limit=500)),key)
                rows = []
                for row in matches:
                    parts = row["components"]
                    breakdown = f'{parts["industry"]} industry + {parts["country"]} country + {parts["size"]} size + {parts["description"]:.1f} description'
                    rows.append(f'<tr><td>{account_link(row["id"],row["name"])}</td><td class="score">{row["score"]:.1f} / 100</td><td>{breakdown}</td><td>{esc(", ".join(row["shared_terms"]) or "None")}</td></tr>')
                results = table(f'Matches for {esc(source["name"])}', ["Account","Score","Score breakdown","Shared terms"],rows,"No similar accounts in the dataset.")
                return layout("Account matching", f'<h1>Account matching</h1><p class="secondary">Rank accounts using industry, country, company size, and TF-IDF similarity on descriptions.</p><section class="panel"><form class="filters" method="get" action="{url(path)}"><label>Reference account<select name="account_id">{accounts}</select></label><button>Find matches</button></form>{results}<p class="secondary form-note">Review each recommendation before acting on it. Scores measure similarity within the dataset.</p></section>')

            if path == "/integration":
                return layout("MCP integration", '<h1>MCP integration</h1><section class="panel"><h2>Tools available over local stdio</h2><p><code>search_accounts</code> finds accounts by name, industry or country. <code>find_similar_accounts</code> returns ranked accounts, component scores and shared terms.</p><p>The tools run on your machine and read the local CRM database. Run <code>python mcp_lab.py</code> from the project folder to inspect the responses.</p></section>')
            return missing()

    return application


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--database", default="instance/crm.sqlite3")
    parser.add_argument("--preview", action="store_true", help="Serve immutable synthetic data")
    args = parser.parse_args()
    if not args.preview:
        Path(args.database).parent.mkdir(parents=True, exist_ok=True)
    app = create_app() if args.preview else create_app(args.database, writable=True)
    with make_server("127.0.0.1", args.port, app) as server:
        print(f"CRM-Foundry at http://127.0.0.1:{args.port}", flush=True)
        server.serve_forever()
