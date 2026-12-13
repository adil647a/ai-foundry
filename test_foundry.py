import asyncio
from io import BytesIO
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlencode
from wsgiref.util import setup_testing_defaults

from app import create_app
from crm import contacts, database, find_similar, list_accounts
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from foundry_wsgi import application

def request(app, route, *, fields=None, prefix="", origin=None, method="GET"):
    path, _, query = route.partition("?")
    environ = {}
    setup_testing_defaults(environ)
    environ.update(PATH_INFO=path, QUERY_STRING=query, SCRIPT_NAME=prefix, HTTP_HOST="127.0.0.1:8000", REQUEST_METHOD=method)
    if fields is not None:
        payload = urlencode(fields).encode()
        environ.update(REQUEST_METHOD="POST", CONTENT_LENGTH=str(len(payload)), CONTENT_TYPE="application/x-www-form-urlencoded")
        environ["wsgi.input"] = BytesIO(payload)
    if origin:
        environ["HTTP_ORIGIN"] = origin
    response = {}
    body = b"".join(app(environ, lambda status, headers: response.update(status=int(status.split()[0]), headers=dict(headers)))).decode()
    return response["status"], response["headers"], body

class PublicTests(unittest.TestCase):
    def test_navigation_and_subdirectory(self):
        for path in ("/", "/accounts", "/accounts/1", "/contacts", "/opportunities", "/match", "/integration", "/styles.css", "/healthz"):
            with self.subTest(path=path):
                status, headers, body = request(application,path,prefix="/ai-foundry/sales-crm")
                self.assertEqual(status,200)
                self.assertIn("Content-Security-Policy",headers)
                if "text/html" in headers["Content-Type"]:
                    self.assertIn('/ai-foundry/sales-crm/styles.css',body)

    def test_public_writes_are_rejected(self):
        for route in ("/accounts/new", "/accounts/1/edit", "/contacts/new", "/opportunities/new", "/opportunities/1/stage"):
            with self.subTest(route=route):
                self.assertEqual(request(application,route,fields={"name":"Injected"})[0],405)
                self.assertEqual(request(application,route)[0],404)
        self.assertNotIn("New account",request(application,"/accounts")[2])

    def test_head_and_source_routes(self):
        code, headers, body = request(application, "/", method="HEAD")
        self.assertEqual((code, body), (200, ""))
        self.assertGreater(int(headers["Content-Length"]), 0)
        for route in ("/app.py", "/passenger_wsgi.py", "/instance/crm.sqlite3", "/.git/config"):
            self.assertEqual(request(application, route)[0], 404)

    def test_stage_filter_and_sample_contacts(self):
        page = request(application, "/opportunities?stage=Discovery")[2]
        self.assertIn("Clinic intake pilot", page)
        self.assertNotIn("Scheduling rollout", page)
        self.assertIn("Mara Vale", request(application, "/contacts")[2])

    def test_browser_output_escapes_search(self):
        body=request(application,"/accounts?q=%3Cscript%3E")[2]
        self.assertIn("&lt;script&gt;",body)
        self.assertNotIn("<script>",body)

    def test_unknown_account(self):
        self.assertEqual(request(application,"/match?account_id=999")[0],404)
        self.assertEqual(request(application,"/accounts/999")[0],404)

class DataTests(unittest.TestCase):
    def test_ranking_breakdown_and_source_exclusion(self):
        with database() as conn:
            rows=find_similar(conn,1)
            self.assertEqual(rows[0]["name"],"Birch Clinic Network")
            self.assertNotIn(1,[r["id"] for r in rows])
            for item in rows:
                self.assertAlmostEqual(item["score"],sum(item["components"].values()))
                self.assertTrue(0 < item["score"] <= 100)

    def test_literal_search_and_row_limit(self):
        with database() as conn:
            self.assertEqual(len(list_accounts(conn,"Canada",2)),2)
            self.assertEqual(list_accounts(conn,"%"),[])
            self.assertEqual(list_accounts(conn,"' OR 1=1 --"),[])

    def test_persistent_database_read_only(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/"test.sqlite3"
            with database(path):
                pass
            with database(path,read_only=True) as conn:
                self.assertEqual(len(list_accounts(conn)),8)
                with self.assertRaises(sqlite3.OperationalError):
                    conn.execute("DELETE FROM accounts")

    def test_existing_database_gains_contacts_without_reseeding_accounts(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "old.sqlite3"
            with database(path) as conn:
                conn.execute("DROP TABLE contacts")
                conn.execute("DELETE FROM metadata WHERE key='contacts-v1'")
                conn.execute("UPDATE accounts SET description='My existing notes' WHERE id=1")
            with database(path) as conn:
                self.assertEqual(len(contacts(conn)), 3)
                self.assertEqual(conn.execute("SELECT description FROM accounts WHERE id=1").fetchone()[0], "My existing notes")
            with database(path) as conn:
                self.assertEqual(len(contacts(conn)), 3)

class LocalTests(unittest.TestCase):
    def setUp(self):
        context=TemporaryDirectory()
        self.addCleanup(context.cleanup)
        self.path=Path(context.name)/"crm.sqlite3"
        self.app=create_app(self.path,writable=True)

    def token(self, path):
        return re.search(r'name="csrf" value="([^"]+)"',request(self.app,path)[2])[1]

    def test_create_account_and_opportunity_and_persist(self):
        form={"name":"Lab Clinic","industry":"Healthcare","country":"Canada","size":"Mid-market","description":"Clinic intake","csrf":self.token("/accounts/new")}
        status, headers, _=request(self.app,"/accounts/new",fields=form)
        self.assertEqual(status,303)
        number=headers["Location"].rsplit("/",1)[-1]
        result=request(self.app,"/opportunities/new",fields={"account_id":number,"name":"Lab Pilot","stage":"Discovery","value":"15000","csrf":self.token("/opportunities/new")})
        self.assertEqual(result[0],303)
        self.assertIn("Lab Pilot",request(create_app(self.path,writable=True),"/opportunities")[2])
        self.assertEqual(request(self.app,"/accounts/new",fields=form)[0],400)

    def test_csrf_and_cross_origin(self):
        self.assertEqual(request(self.app,"/accounts/new",fields={"name":"Bad"})[0],403)
        self.assertEqual(request(self.app,"/accounts/new",fields={"csrf":self.token("/accounts/new")},origin="https://other.example")[0],403)

    def test_invalid_foreign_key_and_negative_value(self):
        token=self.token("/opportunities/new")
        for key,value in [(99,100),(1,-1)]:
            fields={"account_id":key,"name":"Bad Pilot","stage":"Discovery","value":value,"csrf":token}
            self.assertEqual(request(self.app,"/opportunities/new",fields=fields)[0],400)

    def test_edit_account_preserves_related_records_and_validates_names(self):
        endpoint = "/accounts/1/edit"
        fields = {
            "csrf": self.token(endpoint), "name": "Alder Health Updated", "industry": "Healthcare",
            "country": "Canada", "size": "Mid-market", "description": "New synthetic notes",
        }
        status, headers, _ = request(self.app, endpoint, fields=fields)
        self.assertEqual((status, headers["Location"]), (303, "/accounts/1"))
        body = request(self.app, "/accounts/1")[2]
        for value in ("Alder Health Updated", "Mara Vale", "Clinic intake pilot"):
            self.assertIn(value, body)
        fields["name"] = "Birch Clinic Network"
        status, _, error = request(self.app, endpoint, fields=fields)
        self.assertEqual(status, 400)
        self.assertIn("already exists", error)
        self.assertIn('value="Birch Clinic Network"', error)

    def test_add_contact_and_reject_duplicate_email_in_same_account(self):
        endpoint = "/contacts/new"
        fields = {
            "csrf": self.token(endpoint), "account_id": "1", "name": "Lab Contact",
            "role": "Project Lead", "email": "lab@example.com",
        }
        self.assertEqual(request(self.app, endpoint, fields=fields)[0], 303)
        self.assertIn("Lab Contact", request(self.app, "/accounts/1")[2])
        self.assertIn("Lab Contact", request(self.app, "/contacts")[2])
        self.assertEqual(request(self.app, endpoint, fields={**fields, "email": "LAB@example.com"})[0], 400)
        self.assertEqual(request(self.app, endpoint, fields={**fields, "email": "invalid"})[0], 400)

    def test_update_stage_recalculates_dashboard_and_filtered_pipeline(self):
        endpoint = "/opportunities/1/stage"
        fields = {"csrf": self.token(endpoint), "stage": "Closed Won"}
        self.assertEqual(request(self.app, endpoint, fields={**fields, "stage": "Made Up"})[0], 400)
        self.assertEqual(request(self.app, endpoint, fields=fields)[0], 303)
        self.assertNotIn("Clinic intake pilot", request(self.app, "/opportunities?stage=Discovery")[2])
        self.assertIn("Clinic intake pilot", request(self.app, "/opportunities?stage=Closed%20Won")[2])
        overview = request(self.app, "/")[2]
        self.assertIn("CAD $89,000", overview)
        self.assertIn("CAD $84,000", overview)

class MCPTests(unittest.TestCase):
    def test_sdk_discovery_calls_and_validation(self):
        async def scenario(path):
            server=Path(__file__).with_name("mcp_server.py")
            parameters=StdioServerParameters(command=sys.executable,args=[str(server)],env={"FOUNDRY_DB":str(path)})
            async with stdio_client(parameters) as (reader,writer):
                async with ClientSession(reader,writer) as session:
                    hello=await session.initialize()
                    self.assertTrue(hello.protocolVersion)
                    tools=(await session.list_tools()).tools
                    self.assertEqual({tool.name for tool in tools},{"search_accounts","find_similar_accounts"})
                    self.assertTrue(all(tool.annotations.readOnlyHint for tool in tools))
                    found=await session.call_tool("search_accounts",{"query":"SDK sample"})
                    self.assertEqual(found.structuredContent["result"][0]["name"],"SDK sample")
                    matched=await session.call_tool("find_similar_accounts",{"account_id":1,"limit":3})
                    self.assertEqual(matched.structuredContent["result"][0]["name"],"Birch Clinic Network")
                    for args in ({"account_id":999},{"account_id":1,"limit":100}):
                        self.assertTrue((await session.call_tool("find_similar_accounts",args)).isError)
        with TemporaryDirectory() as directory:
            path=Path(directory)/"connector.sqlite3"
            with database(path) as conn:
                conn.execute("INSERT INTO accounts(name,industry,country,size,description) VALUES ('SDK sample','Retail','Canada','Mid-market','Product sales')")
            asyncio.run(scenario(path))
