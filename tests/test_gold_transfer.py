from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace as Item
import unittest
from unittest.mock import MagicMock, patch

from pipeline import gold_transfer as gold


class GoldTransfer(unittest.TestCase):
    def setUp(self):
        self.batch = "a" * 32
        self.obj = Item(name=f"runs/{self.batch}/gold/transfer/part-00000-abc.snappy.parquet", etag="tag", size=123)
        self.bucket = Item(id="bid", name="demo-demo", namespace="ns", compartment_id="c",
                           public_access_type="NoPublicAccess", versioning="Disabled",
                           replication_enabled=False, freeform_tags={"DemoInstance": "i", "DemoOwner": "demo"})
        self.cfg = dict(namespace="ns", dsn="local", adb="db")
        self.state = dict(run_token=self.batch, runs=[self.batch], resource_ids={"bucket": "bid"})
        self.saved = []
        store = self.store = MagicMock()
        self.m = Item(store=store, cfg=self.cfg, name="demo", compartment="c", tags=self.bucket.freeform_tags.copy(),
                      state=self.state, save=lambda: self.saved.append(json.dumps(self.state)))
        store.base_client.endpoint = "https://storage.example.org"
        store.get_bucket.return_value.data = self.bucket
        self.files = [self.obj]
        store.list_objects.return_value.data = Item(objects=self.files, next_start_with=None)
        self.pars = []
        store.list_preauthenticated_requests.side_effect = lambda *_: Item(data=list(self.pars), headers={})
        self.events = []
        self.uri = "/p/SECRET/n/ns/b/demo-demo/o/" + self.obj.name
        store.create_preauthenticated_request.side_effect = self.create
        store.delete_preauthenticated_request.side_effect = self.delete
        connection = patch("oracledb.connect")
        self.connect = connection.start()
        self.addCleanup(connection.stop)
        self.conn = self.connect.return_value.__enter__.return_value
        self.c = self.conn.cursor.return_value
        self.c.connection = self.conn
        self.c.fetchone.side_effect = [None, (0,)]
        self.c.fetchall.return_value = [("P", "-", "-", None, None), ("A", "x", "-", 7, 1), ("E", "x", "1", 7, None)]
        self.c.execute.side_effect = self.sql
        self.c.callproc.side_effect = lambda *_: self.events.append("publish")

    def create(self, ns, bucket, request, **kw):
        self.assertTrue(self.state["gold_par"]["pending"])
        self.assertEqual((ns, bucket, request.object_name, request.access_type),
                         ("ns", "demo-demo", self.obj.name, "ObjectRead"))
        self.assertAlmostEqual((request.time_expires - datetime.now(timezone.utc)).total_seconds(), 300, delta=3)
        self.assertEqual(type(kw["retry_strategy"]).__name__, "NoneRetryStrategy")
        self.events.append("create")
        par = Item(id="pid", name=request.name, object_name=request.object_name,
                   access_type=request.access_type, time_expires=request.time_expires, access_uri=self.uri)
        self.pars.append(par)
        return Item(data=par)

    def delete(self, ns, bucket, pid, **kw):
        self.assertEqual(pid, "pid")
        self.events.append("delete")
        self.pars[:] = [p for p in self.pars if p.id != pid]

    def sql(self, sql, *args, **kw):
        if "copy_data" in sql:
            self.assertIn("file_uri_list=>:uri", sql)
            self.assertNotIn("SECRET", sql)
            self.assertEqual(kw["uri"], self.store.base_client.endpoint + self.uri)
            self.events.append("copy")

    def load(self, **expected):
        gold.transfer(self.m, self.cfg, "password-marker", "snapshot", expected)

    def rejected(self):
        with self.assertRaises(RuntimeError) as caught:
            self.load(x=7)
        self.assertNotIn("SECRET", str(caught.exception))
        self.c.callproc.assert_not_called()
        self.assert_safe()

    def assert_safe(self):
        for marker in ("SECRET", "password-marker", "https://"):
            self.assertNotIn(marker, "".join(self.saved) + json.dumps(self.state))

    def test_order_and_receipt_replay(self):
        self.load(x=7)
        self.connect.assert_called_once_with(user="AIDP_DEMO", password="password-marker", dsn="local")
        self.assertEqual(self.events, ["create", "copy", "delete", "publish"])
        self.assertFalse(self.state["gold_par"]["pending"])
        self.c.fetchone.side_effect = [(self.batch, "snapshot")]
        self.load(x=7)
        self.c.callproc.assert_called_once_with("DEMO_PUBLISH", [self.batch, "snapshot", 1, 1])
        self.store.create_preauthenticated_request.assert_called_once()
        self.store.get_object.assert_not_called()
        self.assert_safe()

    def test_zero(self):
        self.c.fetchall.return_value = self.c.fetchall.return_value[:1]
        self.load()
        self.c.callproc.assert_called_once_with("DEMO_PUBLISH", [self.batch, "snapshot", 0, 0])

    def test_wrong_bucket(self):
        for k, bad in dict(id="other", namespace="other", name="other", compartment_id="other",
                           public_access_type="ObjectRead", replication_enabled=True,
                           versioning="Enabled", freeform_tags={}).items():
            with self.subTest(k=k), patch.object(self.bucket, k, bad), self.assertRaises(ValueError):
                gold.artifact(self.m)
        self.store.create_preauthenticated_request.assert_not_called()

    def test_wrong_file_or_existing_par(self):
        for name in ("runs/other/gold/transfer/part-x.parquet", "part-x.csv", "runs/x/raw/file"):
            with patch.object(self.obj, "name", name), self.assertRaises(ValueError):
                gold.artifact(self.m)
        self.files.append(self.obj)
        with self.assertRaises(ValueError):
            gold.artifact(self.m)
        self.files.pop()
        self.pars.append(Item(id="foreign"))
        self.rejected()
        self.store.delete_preauthenticated_request.assert_not_called()

    def test_modified(self):
        def changed(*args, **kw):
            self.delete(*args, **kw)
            self.obj.etag = "other"
        self.store.delete_preauthenticated_request.side_effect = changed
        self.rejected()

    def test_bad_uri(self):
        self.uri += ",other"
        self.rejected()
        self.assertEqual(self.events, ["create", "delete"])

    def test_expired(self):
        def expired(*args, **kw):
            result = self.create(*args, **kw)
            result.data.time_expires = datetime.now(timezone.utc) - timedelta(seconds=1)
            return result
        self.store.create_preauthenticated_request.side_effect = expired
        self.rejected()
        self.assertEqual(self.events, ["create", "delete"])

    def test_interrupt(self):
        def stop(sql, *args, **kw):
            if "copy_data" in sql:
                raise KeyboardInterrupt()
        self.c.execute.side_effect = stop
        with self.assertRaises(KeyboardInterrupt):
            self.load()
        self.assertFalse(self.state["gold_par"]["pending"])
        self.assert_safe()

    def test_copy_failure_no_repost(self):
        def fail(sql, *args, **kw):
            if "copy_data" in sql:
                raise ValueError("SECRET")
        self.c.execute.side_effect = fail
        self.rejected()
        self.c.fetchone.side_effect = [None]
        self.rejected()
        self.assertEqual(self.events, ["create", "delete"])

    def test_missing_or_wrong_values(self):
        for rows in ([], self.c.fetchall.return_value * 2, self.c.fetchall.return_value[1:],
                     [("P", "-", "-", None, None), ("A", "x", "-", 7, 1), ("E", "x", "1", 8, None)]):
            self.c.fetchall.return_value = rows
            with self.assertRaises(ValueError):
                gold.publish(self.c, self.batch, "snapshot", {"x": 7})
        self.c.callproc.assert_not_called()

    def test_delete_timeout_then_resume(self):
        self.store.delete_preauthenticated_request.side_effect = TimeoutError("SECRET")
        self.rejected()
        self.assertTrue(self.state["gold_par"]["pending"])
        self.store.delete_preauthenticated_request.side_effect = self.delete
        self.c.fetchone.side_effect = [None]
        self.load(x=7)
        self.assertEqual(self.events, ["create", "copy", "delete", "publish"])

    def test_lost_post_response(self):
        def lost(*args, **kw):
            self.create(*args, **kw)
            raise TimeoutError("SECRET")
        self.store.create_preauthenticated_request.side_effect = lost
        self.rejected()
        self.assertEqual(self.events, ["create", "delete"])

    def test_still_listed_or_unrelated(self):
        self.store.delete_preauthenticated_request.side_effect = None
        self.rejected()
        self.assertTrue(self.state["gold_par"]["pending"])
        self.pars[0].access_type = "ObjectWrite"
        with self.assertRaises(RuntimeError):
            gold.recover(self.m)
        self.store.delete_preauthenticated_request.assert_called_once()

    def test_post_unconfirmed_waits_for_expiry(self):
        self.store.create_preauthenticated_request.side_effect = TimeoutError("SECRET")
        self.rejected()
        record = self.state["gold_par"]
        self.assertTrue(record["pending"])
        with self.assertRaises(RuntimeError):
            gold.recover(self.m)
        record["expires"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        gold.recover(self.m)
        self.assertFalse(record["pending"])
        self.store.create_preauthenticated_request.assert_called_once()

    def test_insecure_endpoint(self):
        self.store.base_client.endpoint = "http://storage.example.org"
        self.rejected()
        self.assertEqual(self.events, ["create", "delete"])

    def test_published_id_conflict(self):
        self.c.fetchone.side_effect = [(self.batch, "other")]
        self.rejected()
        self.assertEqual(self.events, [])

    def test_rollback_boundary(self):
        self.c.callproc.side_effect = RuntimeError("SECRET")
        with self.assertRaisesRegex(RuntimeError, "照合失敗"):
            self.load(x=7)
        self.assert_safe()
        self.conn.rollback.assert_called_once()
        self.conn.commit.assert_called_once()  # COPY のみ確定
        self.assertEqual(self.events, ["create", "copy", "delete"])

    def test_unknown_or_multiple_par_ids(self):
        self.store.delete_preauthenticated_request.side_effect = TimeoutError("SECRET")
        self.rejected()
        other = Item(**vars(self.pars[0]))
        other.id = "foreign"
        self.pars.append(other)
        with self.assertRaises(RuntimeError):
            gold.recover(self.m)
        self.pars.pop(0)
        with self.assertRaises(RuntimeError):
            gold.recover(self.m)
        self.store.delete_preauthenticated_request.assert_called_once()
