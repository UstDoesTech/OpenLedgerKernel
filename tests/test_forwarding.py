"""K-26 (D-30): a request for an account homed at another cell is sent on to its home.

The behaviour is proved against real Postgres nodes in crates/api/tests/transfers.rs. These checks
hold the rules that must not drift: what may be sent on, that a client cannot ask for it, that it is
sent on once, and what the documents say."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = (ROOT / "crates" / "api" / "src" / "app.rs").read_text()
INTERNAL = (ROOT / "crates" / "api" / "src" / "internal.rs").read_text()
MAIN = (ROOT / "crates" / "api" / "src" / "main.rs").read_text()


def test_the_forward_endpoint_is_internal_only_and_listed_with_its_documentation():
    assert '("post", "/internal/v1/forward")' in INTERNAL
    assert '.route("/internal/v1/forward"' in INTERNAL
    # The public router has no such route.
    public = APP.split("pub fn router", 1)[1].split("pub fn", 1)[0]
    assert "forward" not in public.split("Router::new()", 1)[1].split(".with_state", 1)[0]
    doc = (ROOT / "api" / "internal.md").read_text()
    assert "### `POST /internal/v1/forward`" in doc


def test_only_a_transfer_and_the_reads_of_an_account_may_be_sent_on():
    body = INTERNAL.split("fn forwardable(", 1)[1].split("/// `POST /internal/v1/forward`", 1)[0]
    assert '("POST", "/v1/transfers") => true' in body
    assert '("GET", p)' in body and "/v1/accounts/" in body and "/balances" in body
    assert "_ => false" in body
    assert "sessions" not in body and "healthz" not in body


def test_a_client_cannot_make_a_request_look_forwarded_and_a_forwarded_one_is_never_sent_on():
    # The mark is an in-process extension that only the internal handler sets, never a header.
    assert "pub(crate) struct Forwarded(pub(crate) Principal);" in APP
    assert APP.count("Forwarded(") >= 2 and "headers.get(\"x-ledger-forwarded\")" not in APP
    assert len(re.findall(r"extensions_mut\(\)\s*\.insert\(Forwarded\(", INTERNAL)) == 1
    assert "if !i.forwarding || was_forwarded {" in APP
    # Every handler that may send a request on asks the one function that holds the rule.
    assert APP.count("forward_if_elsewhere(") == 3  # the three handlers that may send a request on


def test_forwarding_is_off_in_the_library_and_on_in_the_service_unless_it_is_turned_off():
    assert "forwarding: false," in APP
    assert 'std::env::var("LEDGER_FORWARD_TO_HOME").as_deref() != Ok("off")' in MAIN
    assert "LEDGER_FORWARD_TO_HOME" in MAIN.split("use ", 1)[0]


def test_the_api_design_says_how_a_caller_reaches_the_right_cell():
    text = (ROOT / "docs" / "api-design.md").read_text()
    section = text.split("## Reaching the right cell", 1)[1].split("\n## ", 1)[0]
    assert "D-30" in section and "never needs to know which cloud" in section
    assert "sent on once and never again" in section and "503 home_unavailable" in section
    assert "LEDGER_FORWARD_TO_HOME=off" in section
