"""Smoke tests for the VeriCred Flask app.

Every page renders, the risk engine scores each applicant, and the forward /
decline / reopen workflow writes a block to the local ledger. The app's state
and ledger files are redirected to a temporary folder, so running the tests
never changes the repository's data.
"""
import importlib
import os
import shutil
import sys

import pytest

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKERS = ["101", "102", "103", "104"]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    # Work on a copy of the app folder so state.json and the ledger stay untouched.
    work = tmp_path / "app"
    shutil.copytree(APP_DIR, work, ignore=shutil.ignore_patterns("tests", "__pycache__", ".env"))
    monkeypatch.chdir(work)
    monkeypatch.setenv("USE_REAL_BLOCKCHAIN", "false")
    monkeypatch.syspath_prepend(str(work))
    for mod in ("app", "risk_engine", "scoring_engine", "blockchain", "merkle"):
        sys.modules.pop(mod, None)
    app_module = importlib.import_module("app")
    app_module.app.config.update(TESTING=True, SECRET_KEY="test")
    with app_module.app.test_client() as c:
        yield c


@pytest.mark.parametrize("path", ["/", "/portal", "/blockchain", "/about",
                                  "/section/accounts", "/section/transactions"])
def test_pages_render(client, path):
    assert client.get(path).status_code == 200


@pytest.mark.parametrize("worker", WORKERS)
def test_applicant_page_and_recalc(client, worker):
    assert client.get(f"/applicant/{worker}").status_code == 200
    data = client.get(f"/api/recalc/{worker}").get_json()
    assert isinstance(data, dict) and data


def test_forward_decline_reopen_workflow(client):
    before = client.get("/blockchain").data
    r = client.post("/applicant/101/forward", follow_redirects=True)
    assert r.status_code == 200
    r = client.post("/applicant/102/decline", follow_redirects=True)
    assert r.status_code == 200
    r = client.post("/applicant/102/reopen", follow_redirects=True)
    assert r.status_code == 200
    assert client.get("/blockchain").data != before


def test_onchain_connector_works_offline(monkeypatch):
    """The Polygon connector loads its contract ABI and signs transactions without a network."""
    from web3 import Web3

    key = "0x" + "11" * 32
    monkeypatch.setenv("ALCHEMY_RPC_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("ORACLE_PRIVATE_KEY", key)
    monkeypatch.setenv("CONTRACT_ADDRESS", "0x0000000000000000000000000000000000000001")
    monkeypatch.syspath_prepend(os.path.join(APP_DIR, "blockchain_real"))
    sys.modules.pop("onchain_connector", None)
    onchain = importlib.import_module("onchain_connector")

    w3 = Web3()  # not connected
    contract = onchain.get_contract(w3)
    names = {f["name"] for f in contract.abi if f.get("type") == "function"}
    assert {"recordDecision", "getWorkerHistory", "getLatestDecision"} <= names

    account = onchain.get_oracle_account(w3)
    signed = w3.eth.account.sign_transaction(
        {"to": account.address, "value": 0, "gas": 21000, "gasPrice": 1, "nonce": 0, "chainId": 80002},
        private_key=key,
    )
    assert len(signed.raw_transaction) > 0
