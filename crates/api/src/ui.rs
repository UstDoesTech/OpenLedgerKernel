//! The basic page (UI-01, D-20). Five files compiled into the binary and served at `/ui`, so the
//! page and the API share an origin and nothing else has to be set up. They need no token, because
//! they hold none: the page asks for a token by signing in, and keeps it in memory only.
//!
//! Every response says what the page may do (a content security policy that allows only its own
//! files), that it may not be framed, and that nothing is to be kept.

use axum::Router;
use axum::http::{HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::routing::get;

const INDEX: &str = include_str!("../../../ui/index.html");
const SCRIPT: &str = include_str!("../../../ui/app.js");
const STYLE: &str = include_str!("../../../ui/style.css");
const MONEY: &str = include_str!("../../../ui/money.js");
const CURRENCIES: &str = include_str!("../../../ui/currencies.js");

/// What the page may load and where it may send requests: its own origin and nothing else. It may
/// not be framed, set a base address or post a form anywhere.
pub const CONTENT_SECURITY_POLICY: &str = "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";

/// The paths the page is served at. They are not part of the API, so they are not in `ROUTES` or in
/// `api/openapi.yaml`.
pub const UI_PATHS: &[&str] = &[
    "/ui",
    "/ui/",
    "/ui/app.js",
    "/ui/style.css",
    "/ui/money.js",
    "/ui/currencies.js",
];

fn file(kind: &'static str, body: &'static str) -> Response {
    let mut response = (StatusCode::OK, body).into_response();
    let h = response.headers_mut();
    h.insert(header::CONTENT_TYPE, HeaderValue::from_static(kind));
    h.insert(
        header::CONTENT_SECURITY_POLICY,
        HeaderValue::from_static(CONTENT_SECURITY_POLICY),
    );
    h.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    h.insert(header::X_FRAME_OPTIONS, HeaderValue::from_static("DENY"));
    h.insert(
        header::REFERRER_POLICY,
        HeaderValue::from_static("no-referrer"),
    );
    h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    response
}

async fn index() -> Response {
    file("text/html; charset=utf-8", INDEX)
}

async fn script() -> Response {
    file("text/javascript; charset=utf-8", SCRIPT)
}

async fn style() -> Response {
    file("text/css; charset=utf-8", STYLE)
}

async fn money() -> Response {
    file("text/javascript; charset=utf-8", MONEY)
}

async fn currencies() -> Response {
    file("text/javascript; charset=utf-8", CURRENCIES)
}

/// The page's routes.
pub fn routes() -> Router {
    Router::new()
        .route("/ui", get(index))
        .route("/ui/", get(index))
        .route("/ui/app.js", get(script))
        .route("/ui/style.css", get(style))
        .route("/ui/money.js", get(money))
        .route("/ui/currencies.js", get(currencies))
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::body::Body;
    use axum::http::Request;
    use http_body_util::BodyExt;
    use tower::ServiceExt;

    async fn get_path(path: &str) -> (StatusCode, axum::http::HeaderMap, String) {
        let response = routes()
            .oneshot(Request::get(path).body(Body::empty()).unwrap())
            .await
            .unwrap();
        let (parts, body) = response.into_parts();
        let bytes = body.collect().await.unwrap().to_bytes();
        (
            parts.status,
            parts.headers,
            String::from_utf8(bytes.to_vec()).unwrap(),
        )
    }

    #[tokio::test]
    async fn every_file_is_served_without_a_token_and_with_the_right_type() {
        for (path, kind) in [
            ("/ui", "text/html"),
            ("/ui/", "text/html"),
            ("/ui/app.js", "text/javascript"),
            ("/ui/style.css", "text/css"),
            ("/ui/money.js", "text/javascript"),
            ("/ui/currencies.js", "text/javascript"),
        ] {
            let (status, headers, body) = get_path(path).await;
            assert_eq!(status, StatusCode::OK, "{path}");
            assert!(
                headers["content-type"].to_str().unwrap().starts_with(kind),
                "{path}"
            );
            assert!(!body.is_empty(), "{path}");
        }
    }

    #[tokio::test]
    async fn every_response_has_the_policy_no_framing_and_no_caching() {
        for path in UI_PATHS {
            let (_, headers, _) = get_path(path).await;
            assert_eq!(headers["content-security-policy"], CONTENT_SECURITY_POLICY);
            assert_eq!(headers["x-frame-options"], "DENY");
            assert_eq!(headers["x-content-type-options"], "nosniff");
            assert_eq!(headers["referrer-policy"], "no-referrer");
            assert_eq!(headers["cache-control"], "no-store", "{path}");
        }
    }

    #[test]
    fn the_policy_allows_only_the_pages_own_files_and_no_framing() {
        let policy = CONTENT_SECURITY_POLICY;
        assert!(policy.starts_with("default-src 'none'"));
        assert!(policy.contains("script-src 'self'"));
        assert!(policy.contains("frame-ancestors 'none'"));
        for loosened in [
            "unsafe-inline",
            "unsafe-eval",
            "http:",
            "https:",
            "data:",
            "*",
        ] {
            assert!(!policy.contains(loosened), "{loosened}");
        }
    }

    #[tokio::test]
    async fn anything_else_under_ui_is_not_found() {
        for path in ["/ui/other.js", "/ui/../Cargo.toml", "/ui/app.js/x"] {
            let (status, _, _) = get_path(path).await;
            assert_eq!(status, StatusCode::NOT_FOUND, "{path}");
        }
    }

    #[test]
    fn the_page_has_a_language_a_title_a_heading_a_main_region_and_labelled_controls() {
        assert!(INDEX.contains("<html lang=\"en-GB\">"));
        assert!(INDEX.contains("<title>"));
        assert!(INDEX.contains("<main>"));
        assert_eq!(INDEX.matches("<h1").count(), 1);
        assert!(INDEX.contains("<nav id=\"menu\" aria-label=\"Screens\""));
        for id in ["username", "password"] {
            assert!(INDEX.contains(&format!("<label for=\"{id}\">")), "{id}");
            assert!(INDEX.contains(&format!("<input id=\"{id}\"")), "{id}");
        }
        assert!(INDEX.contains("autocomplete=\"current-password\""));
    }

    #[test]
    fn the_page_loads_only_its_own_files_and_has_no_inline_script_or_style() {
        for (name, text) in [
            ("index.html", INDEX),
            ("app.js", SCRIPT),
            ("style.css", STYLE),
            ("money.js", MONEY),
            ("currencies.js", CURRENCIES),
        ] {
            assert!(!text.contains("http://"), "{name}");
            assert!(!text.contains("https://"), "{name}");
            assert!(!text.contains("//cdn"), "{name}");
        }
        assert!(INDEX.contains("<script type=\"module\" src=\"/ui/app.js\">"));
        assert!(INDEX.contains("<link rel=\"stylesheet\" href=\"/ui/style.css\">"));
        assert!(!INDEX.contains("<style"));
        assert!(!INDEX.contains(" style="));
        assert!(!INDEX.contains(" onclick="));
        assert!(!INDEX.contains("<script>"));
    }

    #[test]
    fn the_token_is_kept_in_memory_only_and_never_logged_or_put_in_a_url() {
        for stored in [
            "localStorage",
            "sessionStorage",
            "document.cookie",
            "indexedDB",
            "console.",
            "location.",
            "history.",
            "innerHTML",
            "eval(",
        ] {
            assert!(!SCRIPT.contains(stored), "app.js must not use {stored}");
        }
        assert!(SCRIPT.contains("session.token = issued.token"));
        // Where the token is sent: a header, never a query string.
        assert!(SCRIPT.contains("authorization: `Bearer ${session.token}`"));
        assert!(!SCRIPT.contains("?token"));
    }

    #[test]
    fn money_is_made_from_integers_by_one_function_and_never_from_a_float() {
        for (name, text) in [
            ("app.js", SCRIPT),
            ("money.js", MONEY),
            ("currencies.js", CURRENCIES),
        ] {
            for decimal in [
                "parseFloat",
                "toFixed",
                "toLocale",
                "NumberFormat",
                "Math.",
                "Number(",
                "parseInt",
                "toPrecision",
            ] {
                assert!(!text.contains(decimal), "{name} must not use {decimal}");
            }
            // No scaling by a hundred, which is how pounds and pence get mixed up. (`* 1000` for a
            // timer is not that, so only a standalone 100 counts.)
            for op in ["/ 100", "* 100", "/100", "*100"] {
                for (at, _) in text.match_indices(op) {
                    let next = text[at + op.len()..].chars().next().unwrap_or(' ');
                    assert!(next.is_ascii_digit(), "{name} scales by 100 with {op}");
                }
            }
        }
        // The page shows an amount only through money.js, and reads every reply so that an amount
        // stays text until money.js makes it an integer.
        assert!(SCRIPT.contains(
            "import { addDigits, compareDigits, describeMoney, formatMoney, parseAmount, renderMoney } from \"./money.js\""
        ));
        assert!(SCRIPT.contains("function parseExact(text)"));
        assert!(SCRIPT.contains("parseExact(await reply.text())"));
        assert!(!SCRIPT.contains("reply.json()"));
        assert!(!SCRIPT.contains(".minor"));
        assert!(MONEY.contains("BigInt"));
        // An overdraft typed in is digits only; a transfer amount goes through parseAmount.
        assert!(SCRIPT.contains("/^[0-9]{1,15}$/"));
        assert!(SCRIPT.contains("parseAmount($(\"amount\").value.trim(), currency)"));
    }

    #[test]
    fn the_page_makes_only_the_requests_the_screens_make_and_the_walkthrough_adds_none() {
        // Every path the script asks for, in quotes or backticks.
        let mut paths = std::collections::BTreeSet::new();
        for (at, _) in SCRIPT
            .match_indices("\"/v1/")
            .chain(SCRIPT.match_indices("`/v1/"))
        {
            let rest = &SCRIPT[at + 1..];
            let end = rest.find(['"', '`', '$', '?']).unwrap();
            paths.insert(rest[..end].to_owned());
        }
        let want: std::collections::BTreeSet<String> = [
            "/v1/sessions",
            "/v1/sessions:end",
            "/v1/accounts",
            "/v1/accounts/",
            "/v1/transfers",
            "/v1/journals/",
            "/v1/payments",
            "/v1/payments/",
        ]
        .iter()
        .map(|p| (*p).to_owned())
        .collect();
        assert_eq!(paths, want);
        // The walkthrough uses the page's own call helper, never a fetch of its own.
        let tour = &SCRIPT[SCRIPT.find("// ---- First-run walkthrough ----").unwrap()
            ..SCRIPT.find("// ---- Open an account ----").unwrap()];
        assert!(!tour.contains("fetch("));
        assert!(tour.contains("idempotency") || tour.contains("key: tour.keys"));
    }

    #[test]
    fn a_transfer_has_three_steps_and_focus_moves_to_each_heading() {
        for id in [
            "step-details",
            "review",
            "moved",
            "move-heading",
            "review-heading",
            "moved-heading",
        ] {
            assert!(INDEX.contains(&format!("id=\"{id}\"")), "{id}");
        }
        for heading in ["move-heading", "review-heading", "moved-heading"] {
            assert!(
                INDEX.contains(&format!("<h3 id=\"{heading}\" tabindex=\"-1\">")),
                "{heading} cannot take focus"
            );
        }
        assert!(SCRIPT.contains("function showStep(index, focus)"));
        assert!(SCRIPT.contains("showStep(1, true)"));
        assert!(SCRIPT.contains("showStep(2, true)"));
        // The key is made when the details are reviewed, and kept while they stay the same.
        assert!(SCRIPT.contains("moving.form !== form"));
    }

    #[test]
    fn the_pay_screen_says_it_is_simulated_and_keeps_bank_details_only_for_one_payment() {
        // The screen says so in its notice, on the form, on the review and on the receipt.
        let screen = &INDEX[INDEX.find("id=\"screen-pay\"").unwrap()
            ..INDEX.find("id=\"screen-products\"").unwrap()];
        assert!(screen.contains("id=\"pay-notice\""));
        // The notice, the form, the review and the receipt each say so.
        assert!(
            screen.to_lowercase().matches("no real money move").count() >= 4,
            "{screen}"
        );
        assert!(screen.contains("Simulated: no real money moved."));
        for id in [
            "pay-details",
            "pay-review",
            "pay-receipt",
            "pay-heading",
            "pay-review-heading",
            "pay-receipt-heading",
        ] {
            assert!(screen.contains(&format!("id=\"{id}\"")), "{id}");
        }
        for heading in ["pay-heading", "pay-review-heading", "pay-receipt-heading"] {
            assert!(
                screen.contains(&format!("<h3 id=\"{heading}\" tabindex=\"-1\">")),
                "{heading} cannot take focus"
            );
        }
        // The controls to settle or return exist only in a block that starts hidden, and the page
        // shows it only when the cell runs the simulator.
        assert!(screen.contains("<div id=\"pay-sim\" hidden>"));
        assert!(SCRIPT.contains("$(\"pay-sim\").hidden = simulatorOn !== true;"));
        // Bank details are written once, in the payment's own request, and wiped on every way out.
        assert_eq!(SCRIPT.matches("sort_code").count(), 1);
        assert_eq!(SCRIPT.matches("account_number").count(), 1);
        assert!(SCRIPT.contains("function wipeBankDetails()"));
        assert!(SCRIPT.contains("clearPayment();\n  simulatorOn = null;"));
        assert!(SCRIPT.contains("if (name !== \"pay\") leavePay();"));
        // Nothing prints, and nothing is stored but in variables.
        for banned in ["console.", "sessionStorage", "document.cookie", "history."] {
            assert!(!SCRIPT.contains(banned), "{banned}");
        }
        // The key is made at review and kept while the details stay the same.
        assert!(SCRIPT.contains("paying.form !== form"));
    }

    /// The text of a piece of the page, without its markup.
    fn text_of(html: &str) -> String {
        let mut out = String::new();
        let mut in_tag = false;
        for c in html.chars() {
            match c {
                '<' => in_tag = true,
                '>' => {
                    in_tag = false;
                    out.push(' ');
                }
                c if !in_tag => out.push(c),
                _ => {}
            }
        }
        out
    }

    /// Words that belong to the add-on's products, and so stay out of this repository's screens.
    fn product_words(text: &str) -> Vec<String> {
        let lower = text.to_lowercase();
        let mut found = Vec::new();
        for word in lower.split(|c: char| !c.is_ascii_alphabetic()) {
            for banned in ["interest", "fee", "fees", "card", "cards", "loan", "loans"] {
                if word == banned {
                    found.push(banned.to_owned());
                }
            }
        }
        found
    }

    #[test]
    fn payees_and_limits_live_in_page_variables_and_say_the_kernel_does_not_enforce_them() {
        // The screen says where the details are kept and that the limit is a guard rail.
        let screen = INDEX
            .split("id=\"screen-payees\"")
            .nth(1)
            .and_then(|rest| rest.split("id=\"screen-start\"").next())
            .expect("the payees screen");
        let text = screen.to_lowercase();
        for words in [
            "kept in this page only",
            "gone when you sign out or reload",
            "guard rail",
            "the kernel does not enforce",
        ] {
            assert!(text.contains(words), "the payees screen must say: {words}");
        }
        assert!(!text.contains("not built yet"));
        // Details are held in variables, shown masked, and forgotten on sign-out.
        assert!(SCRIPT.contains("const payees = [];"));
        assert!(SCRIPT.contains("function maskSort("));
        assert!(SCRIPT.contains("function maskAccount("));
        assert!(SCRIPT.contains("function forgetPayees()"));
        assert!(SCRIPT.contains("forgetPayees();"));
        // A limit is checked in BigInt through money.js before the review step, and the refusal
        // says it is a guard rail.
        assert!(SCRIPT.contains("const over = overLimit(currency, parsed.digits);"));
        assert!(SCRIPT.contains("The kernel does not enforce it."));
        // The saved details are never written anywhere but the payment request.
        for sink in ["payee.sort", "payee.number"] {
            for (at, _) in SCRIPT.match_indices(sink) {
                let line_start = SCRIPT[..at].rfind('\n').map_or(0, |n| n + 1);
                let line = SCRIPT[line_start..].lines().next().unwrap();
                assert!(
                    line.contains("maskSort")
                        || line.contains("maskAccount")
                        || line.contains(".value ="),
                    "{sink} is used on a line that is not a mask or a form fill: {line}"
                );
            }
        }
    }

    #[test]
    fn the_products_screen_lists_the_kinds_of_account_and_names_no_add_on_product() {
        let screen = &INDEX[INDEX.find("id=\"screen-products\"").unwrap()
            ..INDEX.find("id=\"screen-payees\"").unwrap()];
        let text = text_of(screen);
        assert_eq!(product_words(&text), Vec::<String>::new(), "{text}");
        // The check itself catches each word, so it cannot pass by looking at nothing.
        for word in ["interest", "a monthly fee", "debit card", "a loan"] {
            assert!(!product_words(word).is_empty(), "{word}");
        }
        // Four kinds: three can be opened, each by a button that carries its starting values, and
        // the settlement account, which the cell makes itself, has no button.
        assert_eq!(screen.matches("<li class=\"account-card\">").count(), 4);
        assert_eq!(screen.matches("class=\"product-open\"").count(), 3);
        for kind in ["plain", "overdraft", "currency"] {
            assert!(
                screen.contains(&format!("data-product=\"{kind}\"")),
                "{kind}"
            );
        }
        assert!(text.contains("Settlement account"));
        assert!(text.contains("you cannot open one here"));
        // Each button's name says what it opens and holds its visible word.
        for piece in screen.split("<button ").skip(1) {
            let tag = piece.split('>').next().unwrap();
            assert!(tag.contains("aria-label=\"Open "), "{tag}");
            assert!(
                tag.contains("data-currency=\"") && tag.contains("data-overdraft=\""),
                "{tag}"
            );
        }
        // The page takes the form's starting values from those buttons.
        assert!(SCRIPT.contains("function chooseProduct(button)"));
        assert!(SCRIPT.contains("getAttribute(\"data-currency\")"));
        assert!(INDEX.contains("id=\"open-chosen\""));
    }

    #[test]
    fn the_currency_exponents_are_the_kernels_own() {
        // The page's table is written from the kernel's list. It must hold the same codes and the
        // same exponent for every one.
        let mut seen = 0;
        for info in ledger_core::Currency::all() {
            let code = info.code().as_str().to_owned();
            let want = match info.minor_units() {
                Some(n) => n.to_string(),
                None => "null".to_owned(),
            };
            assert!(
                CURRENCIES.contains(&format!("  {code}: {want},\n")),
                "ui/currencies.js has the wrong exponent for {code}"
            );
            seen += 1;
        }
        let listed = CURRENCIES
            .lines()
            .filter(|l| l.starts_with("  ") && l.ends_with(','))
            .count();
        assert_eq!(
            listed, seen,
            "ui/currencies.js lists a different number of currencies"
        );
    }

    #[test]
    fn every_file_in_the_ui_folder_is_compiled_in_and_served() {
        let dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ui");
        let mut found = 0;
        for entry in std::fs::read_dir(dir).unwrap() {
            let name = entry.unwrap().file_name().into_string().unwrap();
            if name.ends_with(".md") {
                continue;
            }
            let served = if name == "index.html" {
                "/ui".to_owned()
            } else {
                format!("/ui/{name}")
            };
            assert!(UI_PATHS.contains(&served.as_str()), "{name} is not served");
            found += 1;
        }
        // index.html, app.js, style.css, money.js and currencies.js.
        assert_eq!(found, 5);
    }

    #[test]
    fn the_theme_is_kept_in_the_page_only() {
        assert!(SCRIPT.contains("document.documentElement.dataset.theme"));
        assert!(STYLE.contains("prefers-color-scheme: dark"));
        assert!(STYLE.contains("[data-theme=\"dark\"]"));
        assert!(STYLE.contains("font-variant-numeric: tabular-nums"));
    }

    #[test]
    fn no_failure_shows_what_the_server_said() {
        // The server's title, detail and type can quote an identifier, so none is ever read.
        for read in [
            ".detail",
            ".title",
            ".type",
            ".code",
            "[\"detail\"]",
            "[\"title\"]",
        ] {
            assert!(
                !SCRIPT.contains(read),
                "app.js must not read {read} from an error"
            );
        }
        // Each failure is said from the status alone.
        assert!(SCRIPT.contains("function say(status)"));
        assert!(SCRIPT.contains("say(result.status)"));
        // Values from the server are put on the page as text, never as markup.
        assert!(!SCRIPT.contains("innerHTML"));
        assert!(!SCRIPT.contains("insertAdjacentHTML"));
        assert!(!SCRIPT.contains("document.write"));
    }

    #[test]
    fn every_input_has_a_label_and_every_hint_is_tied_to_its_input() {
        let mut inputs = 0;
        for piece in INDEX.split("<input id=\"").skip(1) {
            let id = piece.split('"').next().unwrap();
            inputs += 1;
            assert!(
                INDEX.contains(&format!("<label for=\"{id}\">")),
                "{id} has no label"
            );
        }
        assert_eq!(
            inputs, 21,
            "username, password, currency, overdraft, account, payer, payee, amount, move-currency, \
             the six text fields of the pay screen, and the six of Payees and limits"
        );
        // The two choices on the pay screen are radio buttons, each inside its own label.
        for id in ["pay-route-bank", "pay-route-ledger"] {
            let at = INDEX.find(&format!("id=\"{id}\"")).unwrap();
            let before = &INDEX[..at];
            assert!(
                before.rfind("<label>").unwrap() > before.rfind("</label>").unwrap_or(0),
                "{id} is not inside a label"
            );
        }
        for hint in [
            "currency-hint",
            "overdraft-hint",
            "account-hint",
            "payer-hint",
            "payee-hint",
            "amount-hint",
            "move-currency-hint",
            "pay-payer-hint",
            "pay-sort-hint",
            "pay-number-hint",
            "pay-payee-hint",
            "pay-amount-hint",
            "pay-currency-hint",
        ] {
            assert!(
                INDEX.contains(&format!("aria-describedby=\"{hint}\"")),
                "{hint}"
            );
            assert!(INDEX.contains(&format!("<p id=\"{hint}\"")), "{hint}");
        }
        assert!(INDEX.contains("<caption>"));
        assert!(INDEX.contains("scope=\"col\""));
        assert!(INDEX.contains("scope=\"row\""));
    }

    #[test]
    fn every_element_the_script_looks_for_is_in_the_page() {
        let mut checked = 0;
        for piece in SCRIPT.split("$(\"").skip(1) {
            let id = piece.split('"').next().unwrap();
            assert!(
                INDEX.contains(&format!("id=\"{id}\"")),
                "app.js looks for #{id}"
            );
            checked += 1;
        }
        assert!(checked > 20);
    }

    #[test]
    fn opening_an_account_sends_an_idempotency_key_and_keeps_it_for_a_repeat_of_the_same_form() {
        assert!(SCRIPT.contains("\"idempotency-key\""));
        assert!(SCRIPT.contains("crypto.randomUUID()"));
        assert!(SCRIPT.contains("pending.form !== form"));
    }
}
