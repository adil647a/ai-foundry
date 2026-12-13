# CRM-Foundry

A lightweight, Salesforce-style portfolio CRM built with Python, SQLite, HTML, and CSS. It supports account search and editing, contacts linked to accounts, opportunity creation and stage changes, dashboard totals, and account matching with visible scores. The optional local connector uses the official open-source MCP Python SDK. The app needs no paid framework, API key, or hosted model.

## Run locally

Use Python 3.11 or later. From the project directory:

```bash
python app.py
```

Open <http://127.0.0.1:8000/>. The app listens on loopback and saves changes to `instance/crm.sqlite3`. On a fresh database it seeds synthetic records. Use the editable workspace with synthetic data. It has no account authentication and is designed to run locally.

Try this workflow:

1. Open **Accounts → New account** and create a fictional account.
2. On the account page, add a contact and a CAD 15,000 **Discovery** opportunity.
3. Open **Pipeline**, find the opportunity, then choose **Update stage → Closed Won**.
4. Check **Overview**. Starting from the seed data, the final open pipeline is CAD 134,000 and closed won is CAD 54,000.
5. Open **Account matching** and compare accounts. In a fresh database, **Birch Clinic Network** is the highest match for **Alder Health Systems**, with a score of **84.3/100**.

Description similarity uses TF-IDF cosine scores and combines them with industry, country, and company size. Scores measure similarity within the current dataset.

## MCP connector and tests

In a virtual environment, install the pinned SDK and run the client and suite:

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements-mcp.txt
python mcp_lab.py
python -m unittest discover -v
```

The connector exposes `search_accounts` and `find_similar_accounts` over local stdio. Both use the local SQLite database in read-only mode when it exists. Set `FOUNDRY_DB` to its absolute path when the host runs from another working directory.

The suite covers form handling, account and contact linkage, stage transitions, totals, matching, SQLite migration, and official SDK tool calls. It also exercises the local HTTP server with the intended deployment prefix. GitHub Actions runs the same suite when the source and workflow are pushed to [adil647a/ai-foundry](https://github.com/adil647a/ai-foundry).

## GoDaddy cPanel release

Live demo: <https://omnixd.com/ai-foundry/crm-foundry/>. Reserve this application URL for CRM-Foundry so other portfolio projects can share `/ai-foundry/`.

The Passenger entry point, `foundry_wsgi.py:application`, serves a read-only demo with synthetic records, no public write endpoints, and no persistent public database. Preview that mode locally with:

```bash
python app.py --preview
```

1. With approval for the isolated app registration, open **cPanel → Setup Python App**. Choose Python 3.11 or later where available. Scope the application URL to `omnixd.com/ai-foundry/crm-foundry`, startup file to `foundry_wsgi.py`, and entry point to `application`.
2. Use an approved isolated app root. Only `app.py`, `crm.py`, `styles.css`, and `foundry_wsgi.py` are runtime files. Keep the source ZIP, .git directory, tests, local database, and MCP connector out of the web-serving directory. If the app root is under `public_html/ai-foundry`, protect the runtime source against direct HTTP access before release.
3. Verify the exact HTTPS URL, `/styles.css`, `/contacts`, `/opportunities`, `/match`, and `/healthz`. Confirm that create requests receive 405 and direct requests for Python source or SQLite files receive 403 or 404. Test desktop and mobile navigation.
4. If a live check fails, stop this application only. Leave other cPanel application registrations, files, and domain settings alone.

The supplied GitHub workflow performs testing only. It contains no push-to-host credentials or automated cPanel changes.

## Verified release

The deployed runtime used GoDaddy cPanel Python 3.11.18. Its public dashboard,
stylesheet, contacts, accounts, pipeline, matching, and health routes returned
HTTP 200. A public contact creation request returned 405. A request for Python
source under the app URL returned 404, and the dedicated runtime directory
returned 403 for direct source requests. The public app was checked in the
connected Chrome session. The automated suite runs locally without touching cPanel.
