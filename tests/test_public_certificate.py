"""S-16d (D-37): the API's public listener can show a certificate of its own.

Text checks of the boot module and the Azure API module. The binary's behaviour is tested in
crates/api/tests/tls.rs and crates/api/tests/binary.rs."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOOT = (ROOT / "infra" / "modules" / "api-boot" / "main.tf").read_text()
BOOT_VARS = (ROOT / "infra" / "modules" / "api-boot" / "variables.tf").read_text()
AZURE = (ROOT / "infra" / "modules" / "api" / "azure" / "main.tf").read_text()
AZURE_VARS = (ROOT / "infra" / "modules" / "api" / "azure" / "variables.tf").read_text()


def test_the_switch_is_off_by_default_so_a_cell_that_does_not_use_it_is_unchanged():
    for text in (BOOT_VARS, AZURE_VARS):
        block = text.split('variable "public_certificate"')[1].split("\n}\n")[0]
        assert "type        = bool" in block and "default     = false" in block


def test_with_it_on_the_two_files_are_required_and_passed_to_the_service():
    assert 'public_secret_files = var.public_certificate ? ["public.crt", "public.key"] : []' in BOOT
    # Required, not optional: a secret without them stops the start, so the cell's certificate is never
    # shown on the public port by mistake.
    assert "concat(local.secret_files, local.public_secret_files," in BOOT
    assert "optional:public" not in BOOT
    env = BOOT.split("public_environment = ")[1].split("\n  } : {}")[0]
    assert "LEDGER_PUBLIC_TLS_CERT_FILE" in env and "public.crt" in env
    assert "LEDGER_PUBLIC_TLS_KEY_FILE" in env and "public.key" in env
    assert "[for k, v in local.public_environment : \"--env ${k}=${v}\"]" in BOOT


def test_the_cells_own_pair_still_serves_the_internal_listener():
    env = re.search(r"environment = \{(.*?)\n  \}", BOOT, re.S).group(1)
    assert "LEDGER_TLS_CERT_FILE" in env and "server.crt" in env
    assert "LEDGER_PUBLIC_TLS_CERT_FILE" not in env, "only added when the switch is on"


def test_the_azure_api_module_passes_the_switch_on():
    assert "public_certificate  = var.public_certificate" in AZURE
