"""K-24bn: the runbook for proving a Lakebase cell on a real project by hand names only settings, files,
printed lines and error messages that the code has, goes in the order a person does it, says what is not
proven and which task closes it, and holds no host, role, token or secret."""
import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
RUNBOOKS = ROOT / "docs" / "runbooks"
RUNBOOK = RUNBOOKS / "proving-lakebase.md"
TEXT = RUNBOOK.read_text()
API_SRC = ROOT / "crates" / "api" / "src"
SOURCE = "\n".join(p.read_text() for p in sorted(API_SRC.glob("*.rs")))
DBAUTH = (API_SRC / "dbauth.rs").read_text()
MAIN = (API_SRC / "main.rs").read_text()
ROLE = (API_SRC / "application_role.rs").read_text()
SMOKE = (ROOT / "scripts" / "smoke_write.sh").read_text()
PLAN = yaml.safe_load((ROOT / "plan" / "tasks.yaml").read_text())
TASKS = {t["id"]: t for t in PLAN["tasks"]}
DECISIONS = {d["id"]: d for d in PLAN["decisions"]}


def section(title: str) -> str:
    """The text under one level 2 heading, up to the next one."""
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", TEXT, re.S | re.M)
    assert match, f"no heading {title!r}"
    return match.group(1)


def code_blocks(language: str | None = None) -> list[str]:
    blocks = re.findall(r"```(\w*)\n(.*?)```", TEXT, re.S)
    return [body for lang, body in blocks if language is None or lang == language]


# ---- the settings ---------------------------------------------------------------------------------


def test_every_setting_it_names_is_one_the_code_or_the_smoke_script_reads():
    names = set(re.findall(r"\bLEDGER_[A-Z0-9_]+\b", TEXT))
    assert names, "the runbook names no settings"
    for name in sorted(names):
        if name in {"LEDGER_API_URL", "LEDGER_API_TOKEN_FILE"}:
            assert name in SMOKE, f"{name} is not read by scripts/smoke_write.sh"
        else:
            assert f'"{name}"' in SOURCE, f"{name} is not read by ledger-api"


def test_the_settings_table_matches_what_each_command_reads():
    # The role step reads the administrator's two files and the application role, and nothing of the API's
    # own connection file, so the table says "managed-role only" for exactly those.
    role = MAIN[MAIN.index("async fn managed_role_command") : MAIN.index("async fn main")]
    for name in ("LEDGER_ADMIN_DB_FILE", "LEDGER_APPLICATION_ROLE"):
        assert f'"{name}"' in role, name
    assert "LEDGER_ADMIN_OAUTH_FILE" in MAIN[MAIN.index("fn lakebase_administrator") :]
    for name in ("LEDGER_ADMIN_DB_FILE", "LEDGER_ADMIN_OAUTH_FILE", "LEDGER_APPLICATION_ROLE"):
        assert re.search(rf"\| `{name}` \|[^\n]*`managed-role` only \|", TEXT), name
    # The migrate command signs in with the API's own settings, so it needs no administrator setting.
    migrate = MAIN[MAIN.index("async fn migrate_command") : MAIN.index("fn lakebase_administrator")]
    assert "LEDGER_ADMIN" not in migrate and "connect_database" in migrate
    # The schema defaults to `ledger`, which is what the page says to leave it as.
    assert '.unwrap_or_else(|_| "ledger".to_owned())' in MAIN


def test_the_sign_in_file_it_shows_has_the_keys_the_code_reads_and_only_those():
    block = json.loads(code_blocks("json")[0])
    assert set(block) == {"workspace", "client_id", "client_secret", "endpoint"}
    for key in ("workspace", "client_id", "endpoint"):
        assert f'text_of(&v, "{key}")' in DBAUTH, key
    assert '.get("client_secret")' in DBAUTH
    # Every value is a placeholder, so the page cannot hold a real one.
    assert all(re.fullmatch(r"<[^<>]+>", value) for value in block.values())


def test_the_connection_file_it_shows_is_one_line_with_no_password_and_the_code_refuses_one_with_a_password():
    line = next(b for b in code_blocks("") if b.startswith("host="))
    assert "password" not in line.lower() and len(line.strip().splitlines()) == 1
    assert "dbname=databricks_postgres" in line and "port=5432" in line
    assert "LEDGER_DB_FILE: holds a password, but LEDGER_DB_SIGN_IN says the role belongs to an identity" in SOURCE


def test_the_tokens_file_it_shows_follows_the_rules_the_code_enforces():
    block = next(b for b in code_blocks("json") if "tenant" in b)
    entry = json.loads(block)[0]
    assert set(entry) == {"token", "tenant", "principal"}
    assert entry["tenant"].startswith("ten_") and entry["principal"].startswith("usr_")
    auth = (API_SRC / "auth.rs").read_text()
    assert '"usr_"' in auth and '"ten_"' in (ROOT / "crates" / "ledger-core" / "src" / "id.rs").read_text()
    assert "token.len() < 32" in auth and "at least 32 characters" in TEXT


# ---- the order -----------------------------------------------------------------------------------


def test_the_steps_are_numbered_in_order_and_in_the_order_a_person_does_them():
    headings = re.findall(r"^## (\d+)\. ", TEXT, re.M)
    assert headings == [str(n) for n in range(1, 10)]
    order = [
        "create-project",  # 1, the project
        "Give the API principal permission",  # 2
        "ledger-api managed-role",  # 4
        "generate-database-credential",  # 5
        "ledger-api migrate",  # 6
        "scripts/smoke_write.sh",  # 7
        "delete-project",  # 9
    ]
    positions = [TEXT.index(marker) for marker in order]
    assert positions == sorted(positions), "the steps are out of order"
    assert TEXT.index("## 8.") > TEXT.index("## 7.") and TEXT.index("## 9.") > TEXT.index("## 8.")


def test_the_role_step_is_run_twice_and_the_checks_come_after_it():
    four = TEXT[TEXT.index("## 4. ") : TEXT.index("## 5. ")]
    assert "Run it twice" in four and "exit with 0" in four
    five = TEXT[TEXT.index("## 5. ") : TEXT.index("## 6. ")]
    for column in ("rolcanlogin", "rolsuper", "rolcreaterole", "rolcreatedb", "databricks_superuser", "nspowner", "'ledger'"):
        assert column in five, column
    assert "`t, f, f, f`" in five and "then `0`" in five and "then `t`" in five


# ---- what each step prints, and what a failure looks like -----------------------------------------


def test_the_lines_it_says_a_step_prints_are_lines_the_code_prints():
    assert 'managed role: statements run: {}, failed: 0' in ROLE
    assert "ledger-api: managed role: statements run: 10, failed: 0" in TEXT
    # The number is pinned by two Rust tests, one over the statements and one over a real run.
    assert "assert_eq!(a.len(), 10);" in ROLE
    assert "assert_eq!(report.statements_run, 10);" in (ROOT / "crates" / "api" / "tests" / "application_role_lakebase.rs").read_text()
    assert "ledger-api: schema {schema} is at version {latest} ({} applied, {} already there)" in MAIN
    latest = max(int(p.name[:4]) for p in (ROOT / "crates" / "ledger-store" / "migrations").glob("*.sql"))
    # The page quotes the first run's version. When a migration is added, the number here must be looked at.
    assert latest == 8, "a migration was added: check the version the runbook quotes"
    assert "ledger-api: schema ledger is at version 8 (8 applied, 0 already there)" in TEXT
    assert "(0 applied, 8 already there)" in TEXT
    assert "ledger-api: cell {node} listening on {public_addr}" in MAIN
    assert 'echo "steps: $steps, failed: $failed"' in SMOKE
    assert "steps: 9, failed: 0" in TEXT


# The messages the page quotes. Each is a phrase the code produces, so a wording change fails here.
MESSAGES = {
    "the identity service did not answer": DBAUTH,
    "the identity service refused this machine's identity": DBAUTH,
    "the database refused a statement while": ROLE,
    "managed-role: LEDGER_ADMIN_OAUTH_FILE must not be the API's own LEDGER_DB_OAUTH_FILE": MAIN,
    "managed-role: set LEDGER_APPLICATION_ROLE to the service principal's application id": MAIN,
    "a role, database or schema name is not allowed": ROLE,
    "LEDGER_DB_FILE: holds a password": SOURCE,
    "lost the connection to the cell's database and could not sign in again within the lease": SOURCE,
    "the cell's database has no ledger schema at this version: migrate it first": MAIN,
}


def failure_rows() -> list[tuple[str, str]]:
    rows = section("What a failure looks like")
    cells = re.findall(r"^\| (`[^|]+`) \| ([^|]+) \|$", rows, re.M)
    assert len(cells) >= 8, "the failure table is missing rows"
    return cells


def test_every_message_in_the_failure_table_is_one_the_code_can_say():
    for message, _why in failure_rows():
        phrase = message.strip("`")
        phrase = re.sub(r" while (making|limiting) the role$", " while", phrase)
        assert phrase in MESSAGES, f"{phrase!r} is not a message this test knows the source of"
        assert phrase in MESSAGES[phrase], f"{phrase!r} is not in the code"


def test_the_two_role_steps_it_names_are_steps_the_code_has():
    assert '"making the role"' in ROLE and '"limiting the role"' in ROLE
    assert "the database refused a statement while {doing}" in ROLE
    for step in ("making the role", "limiting the role"):
        assert f"`the database refused a statement while {step}`" in TEXT


def test_every_message_the_page_quotes_outside_the_table_is_in_the_code():
    for phrase in (
        "lost the connection to the cell's database and could not sign in again within the lease",
        "the cell's database has no ledger schema at this version: migrate it first",
    ):
        assert phrase in TEXT and phrase in SOURCE, phrase


def test_it_says_what_the_role_the_function_makes_is_and_the_code_does_it():
    for needle in ("databricks_create_role", "databricks_superuser", "search_path"):
        assert needle in ROLE, needle
    assert "`databricks_create_role`" in TEXT and "takes away `databricks_superuser`" in TEXT


# ---- the sign-in problems the first run found, and the failures it names --------------------------


def test_the_token_call_limit_it_blames_is_five_seconds_in_the_code():
    assert "Duration::from_secs(5)" in DBAUTH and "five second limit" in TEXT


def test_it_asks_for_all_apis_and_says_a_read_only_secret_is_refused():
    assert "scope=all-apis" in DBAUTH
    assert "Scopes 'all-apis' are not assigned" in TEXT and "Read and Write" in TEXT


def test_it_says_recovery_is_by_a_new_sign_in_inside_the_lease():
    assert "pub fn keep_connected(" in SOURCE and "give_up" in SOURCE
    assert "signs in again with a fresh token" in TEXT


# ---- what is not proven ---------------------------------------------------------------------------


def test_every_gap_it_names_is_a_task_in_the_plan_and_the_open_decision_is_open():
    last = section("What is still not proven")
    named = set(re.findall(r"\bK-\d+[a-z]*\b|\bI-\d+[a-z]*\b", last))
    assert {"K-24bo", "K-24bp", "K-24bq", "K-24br", "K-24bl"} <= named
    for task in named:
        assert task in TASKS, f"{task} is not in plan/tasks.yaml"
    assert "D-29" in last and "D-29" in DECISIONS
    assert TASKS["K-24bo"]["decisions"] == ["D-29"]


def test_it_says_twice_that_the_first_entry_and_the_recovery_were_not_run_against_lakebase():
    assert TEXT.count("**Not yet run against Lakebase.**") == 2
    assert "Steps 7 and 8 have not been run against a Lakebase project" in TEXT


def test_it_says_federation_and_private_link_are_not_proven():
    last = section("What is still not proven")
    assert "federation" in last and "Private Link" in last


# ---- safety --------------------------------------------------------------------------------------


def test_it_holds_no_host_id_token_secret_or_address():
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", TEXT), "a real id is in the page"
    assert not re.search(r"[\w.+-]+@[\w-]+\.\w+", TEXT), "an email address is in the page"
    assert not re.search(r"\b[A-Za-z0-9_-]{40,}\b", TEXT), "a long token-like string is in the page"
    for url in re.findall(r"https?://[^\s)`\"]+", TEXT):
        assert url.startswith(("http://127.0.0.1:2379", "http://127.0.0.1:8080")), url
    assert not re.search(r"databricks\.com|azuredatabricks|\.gcp\.|dbc-[0-9a-f]", TEXT)
    for word in ("Bearer ey", "eyJ"):
        assert word not in TEXT


def test_it_never_tells_a_person_to_change_a_cloud_environment_or_dispatch_a_workflow():
    code = "\n".join(code_blocks())
    for bad in (r"\btofu\b", r"\bterraform\b", r"\baws\b", r"\baz\b", r"\bgcloud\b", r"\bkubectl\b"):
        assert not re.search(bad, code), bad
    for name in ("infra-apply", "infra-environment", "rotate-credentials", "publish-images"):
        assert name not in TEXT, name
    assert "An agent never does" in TEXT


def test_it_says_where_the_files_live_and_never_to_paste_them():
    assert "outside the repository" in TEXT and "readable only by you" in TEXT
    assert "Never put one in an issue, a pull request or a log" in TEXT


def test_it_says_the_json_goes_in_a_file_because_some_shells_strip_quotes():
    assert "--json @project.json" in TEXT and "strip the double quotes" in TEXT


def test_it_never_calls_customers_the_business():
    assert "the business" not in TEXT


# ---- links ---------------------------------------------------------------------------------------


def test_every_link_and_path_it_names_exists():
    for target in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", TEXT):
        assert (RUNBOOK.parent / target).resolve().exists(), target
    for token in re.findall(r"`([^`\n]+)`", TEXT):
        if re.match(r"^(infra|scripts|docs|tests|\.github|crates)/", token) and "<" not in token:
            assert (ROOT / token).exists(), token
    assert (ROOT / "scripts" / "smoke_write.sh").is_file()


def test_it_is_in_the_runbooks_index_and_the_fit_page_points_to_it():
    assert "(proving-lakebase.md)" in (RUNBOOKS / "README.md").read_text()
    assert "runbooks/proving-lakebase.md" in (ROOT / "docs" / "lakebase-fit.md").read_text()
