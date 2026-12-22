"""A MongoDB source login must be read-only, and the server must say so (connectionStatus with
showPrivileges): a user with only the read role passes; readWrite, a custom role that can insert, or a
server without access control is refused, on the Setup page's Test and again at every run start."""

import os

import pytest

from amigo import connections
from tests.test_api import env  # noqa: F401  (fixture)

READ_ONLY = {"authInfo": {
    "authenticatedUsers": [{"user": "amigo_reader", "db": "admin"}],
    "authenticatedUserRoles": [{"role": "read", "db": "shop"}],
    "authenticatedUserPrivileges": [
        {"resource": {"db": "shop", "collection": ""}, "actions": ["find", "listCollections", "collStats"]},
        {"resource": {"cluster": True}, "actions": ["serverStatus"]},  # cluster actions change no data
    ]}, "ok": 1.0}
READ_WRITE = {"authInfo": {
    "authenticatedUsers": [{"user": "app", "db": "admin"}],
    "authenticatedUserRoles": [{"role": "readWrite", "db": "shop"}],
    "authenticatedUserPrivileges": [
        {"resource": {"db": "shop", "collection": ""}, "actions": ["find", "insert", "update", "remove"]}]}, "ok": 1.0}
CUSTOM_INSERT = {"authInfo": {
    "authenticatedUsers": [{"user": "etl", "db": "admin"}],
    "authenticatedUserRoles": [{"role": "etlRole", "db": "admin"}],
    "authenticatedUserPrivileges": [
        {"resource": {"db": "shop", "collection": "orders"}, "actions": ["find", "insert"]}]}, "ok": 1.0}
WRITES_ELSEWHERE = {"authInfo": {
    "authenticatedUsers": [{"user": "amigo_reader", "db": "admin"}],
    "authenticatedUserRoles": [{"role": "read", "db": "shop"}, {"role": "readWrite", "db": "scratch"}],
    "authenticatedUserPrivileges": [
        {"resource": {"db": "shop", "collection": ""}, "actions": ["find"]},
        {"resource": {"db": "scratch", "collection": ""}, "actions": ["find", "insert"]}]}, "ok": 1.0}
NO_AUTH = {"authInfo": {"authenticatedUsers": [], "authenticatedUserRoles": [],
                        "authenticatedUserPrivileges": []}, "ok": 1.0}


class FakeClient:
    def __init__(self, status):
        self.status, self.commands = status, []

    def server_info(self):
        return {"version": "7.0.26"}

    def __getitem__(self, db):
        client = self

        class Db:
            def command(self, cmd):
                client.commands.append((db, cmd))
                return client.status
        return Db()

    def close(self):
        pass


@pytest.fixture
def fake(monkeypatch):
    def use(status):
        client = FakeClient(status)
        monkeypatch.setattr(connections, "_mongo_client", lambda uri: client)
        return client
    return use


def test_a_user_with_only_the_read_role_passes(fake):
    client = fake(READ_ONLY)
    result = connections.test_mongodb("mongodb://amigo_reader:x@db:27017", "shop")
    assert result["ok"] and "can only read on shop" in result["message"], result
    assert client.commands == [("shop", {"connectionStatus": 1, "showPrivileges": True})]


@pytest.mark.parametrize("status, says", [
    (READ_WRITE, "role readWrite on shop"),
    (CUSTOM_INSERT, "insert on shop.orders"),
])
def test_a_user_that_can_write_the_source_is_refused(fake, status, says):
    fake(status)
    result = connections.test_mongodb("mongodb://u:x@db:27017", "shop")
    assert result == {"ok": False, "not_read_only": True, "message": result["message"]}
    assert says in result["message"] and "only the read role" in result["message"]  # and the hint


def test_write_access_to_another_database_does_not_count(fake):
    fake(WRITES_ELSEWHERE)
    assert connections.test_mongodb("mongodb://u:x@db:27017", "shop")["ok"]
    # without a known source database every database counts
    assert connections.test_mongodb("mongodb://u:x@db:27017")["not_read_only"]


def test_the_uri_names_the_database_when_the_config_does_not(fake):
    client = fake(WRITES_ELSEWHERE)
    assert connections.test_mongodb("mongodb://u:x@db:27017/shop")["ok"]
    assert client.commands[0][0] == "shop"


def test_a_server_without_access_control_cannot_prove_read_only(fake):
    fake(NO_AUTH)
    result = connections.test_mongodb("mongodb://localhost:27017", "shop")
    assert not result["ok"] and result["not_read_only"]
    assert "can't prove it is read-only" in result["message"]


def test_a_run_on_a_mongodb_source_is_refused_when_the_login_can_write(env, fake, monkeypatch):  # noqa: F811
    """The run-start recheck (refuse_unless_connected) covers a MongoDB source too."""
    from tests.test_api import REPO

    text = (REPO / "configs" / "shop_mongo.toml").read_text().replace('"../seed/', f'"{REPO}/seed/')
    (env.configs / "shop_mongo.toml").write_text(text)
    monkeypatch.setenv("SOURCE_MONGODB_URI", "mongodb://app:x@db:27017")
    client = fake(READ_WRITE)
    r = env.client.post("/api/runs", json={"config": "shop_mongo", "task": "shop_mongo", "dry_run": True},
                        headers=env.as_("oscar"))
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["missing"] == ["Source, MongoDB (read-only)"] and "not read-only" in detail["message"]
    assert client.commands[0][0] == "shop"  # the config's [source] database
    assert env.client.get("/api/runs", headers=env.as_("vera")).json() == []  # nothing was started


def live_server() -> str:
    """A real MongoDB: CI's service (no access control) or the compose `mongo` profile (access control on)."""
    pymongo = pytest.importorskip("pymongo")
    uri = os.environ.get("AMIGO_TEST_MONGODB_URI") or "mongodb://localhost:27017"
    try:
        pymongo.MongoClient(uri, serverSelectionTimeoutMS=1000).server_info()
    except pymongo.errors.PyMongoError:
        if os.environ.get("AMIGO_TEST_MONGODB_URI"):
            raise
        pytest.skip("no MongoDB: docker compose --profile mongo up -d mongo, or set AMIGO_TEST_MONGODB_URI")
    return uri


def test_a_live_connection_that_is_not_logged_in_is_refused():
    """Live: without a user, nothing proves the login can't write. On CI's server (no access control)
    it really can; on the compose server it is simply not logged in. Both are refused."""
    result = connections.test_mongodb(live_server(), "shop")
    assert not result["ok"] and result["not_read_only"], result
    assert "Connected to MongoDB" in result["message"]


def test_the_compose_reader_passes_and_the_admin_is_refused():
    """Live, against the compose `mongo` profile: seed/mongo_roles.js creates amigo_reader (read only)."""
    import pymongo

    live_server()
    reader = "mongodb://amigo_reader:{}@localhost:27017/?authSource=admin".format(
        os.environ.get("AMIGO_READER_PASSWORD", "amigo_reader"))
    try:
        pymongo.MongoClient(reader, serverSelectionTimeoutMS=1000).admin.command("ping")
    except pymongo.errors.PyMongoError:
        pytest.skip("this MongoDB has no amigo_reader (CI's service runs without access control)")
    assert connections.test_mongodb(reader, "shop")["ok"]
    admin = os.environ.get("MONGODB_ADMIN_URI", "mongodb://amigo_admin:amigo_admin@localhost:27017/?authSource=admin")
    refused = connections.test_mongodb(admin, "shop")
    assert refused["not_read_only"] and "role root" in refused["message"] and "more" in refused["message"]
