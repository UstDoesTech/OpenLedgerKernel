"""S-16f (D-36): the API checks the Front Door id. Text checks of the modules; the behaviour is tested in
crates/api/tests/front_door.rs and crates/api/tests/binary.rs."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOOT = (ROOT / "infra" / "modules" / "api-boot" / "main.tf").read_text()
BOOT_VARS = (ROOT / "infra" / "modules" / "api-boot" / "variables.tf").read_text()
AZURE = (ROOT / "infra" / "modules" / "api" / "azure" / "main.tf").read_text()
AZURE_VARS = (ROOT / "infra" / "modules" / "api" / "azure" / "variables.tf").read_text()


def test_the_check_is_off_unless_an_id_is_given_and_an_id_must_be_a_guid():
    block = BOOT_VARS.split('variable "front_door_id"')[1].split("\n}\n")[0]
    assert 'default     = ""' in block and "can(regex(" in block and '{8}-' in block
    assert 'default     = ""' in AZURE_VARS.split('variable "front_door_id"')[1].split("\n}\n")[0]


def test_the_setting_reaches_the_service_only_when_there_is_an_id():
    env = BOOT.split("front_door_environment = ")[1].split("\n  } : {}")[0]
    assert 'var.front_door_id != ""' in BOOT and "LEDGER_FRONT_DOOR_ID = var.front_door_id" in env
    assert '[for k, v in local.front_door_environment : "--env ${k}=${v}"]' in BOOT


def test_the_azure_api_module_passes_the_id_on():
    assert "front_door_id       = var.front_door_id" in AZURE
