import json
import unittest
from pathlib import Path
from unittest import mock

from bridgely_client import HTTPError, BridgelyClient, BridgelyClientConfig


def make_response(payload):
    response = mock.Mock()
    response.content = json.dumps(payload).encode("utf-8")
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


def build_client(session=None):
    session = session or mock.Mock()
    session.headers = {}
    config = BridgelyClientConfig(base_url="https://example.org/api", token="Bearer token")
    return BridgelyClient(config, session=session)


class BridgelyClientTests(unittest.TestCase):
    def test_bulk_upsert_children_wraps_payload(self):
        session = mock.Mock()
        session.headers = {}
        session.request.return_value = make_response({"status": "success"})
        client = build_client(session=session)

        payload = [{"externalId": "A1"}]
        client.bulk_upsert_children(payload)

        session.request.assert_called_once()
        args, kwargs = session.request.call_args
        self.assertEqual(args[0], "POST")
        self.assertEqual(args[1], "https://example.org/api/causes/bulk")
        self.assertEqual(kwargs["json"]["children"], payload)

    def test_upload_profile_photo_reads_file(self):
        photo = Path("tests") / "sample.jpg"
        photo.parent.mkdir(exist_ok=True)
        photo.write_bytes(b"img")
        self.addCleanup(lambda: photo.unlink(missing_ok=True))

        session = mock.Mock()
        session.headers = {}
        response = mock.Mock()
        response.content = b"{}"
        response.json.return_value = {}
        response.raise_for_status.return_value = None
        session.patch.return_value = response

        client = build_client(session=session)
        client.upload_profile_photo(external_id="child-1", program_id="program-1", photo_path=str(photo))

        session.patch.assert_called_once()
        _, kwargs = session.patch.call_args
        self.assertEqual(kwargs["data"]["externalId"], "child-1")
        self.assertEqual(kwargs["data"]["program"], "program-1")

    def test_get_child_by_external_id_handles_list_response(self):
        client = build_client()
        client._request = mock.Mock(return_value={"children": [{"externalId": "abc", "name": "Test"}]})

        record = client.get_child_by_external_id("abc")

        self.assertEqual(record["name"], "Test")

    def test_get_child_by_external_id_handles_404(self):
        client = build_client()
        error = HTTPError("not found")
        error.response = mock.Mock(status_code=404)
        client._request = mock.Mock(side_effect=error)

        self.assertIsNone(client.get_child_by_external_id("missing"))

    def test_get_child_by_external_id_bubbles_other_errors(self):
        client = build_client()
        error = HTTPError("boom")
        error.response = mock.Mock(status_code=500)
        client._request = mock.Mock(side_effect=error)

        with self.assertRaises(HTTPError):
            client.get_child_by_external_id("child")


if __name__ == "__main__":
    unittest.main()
