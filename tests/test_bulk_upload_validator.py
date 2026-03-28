import unittest
from pathlib import Path

from bulk_upload import BulkUploadValidator

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "bulk_upload_docs" / "student_upload.schema.json"


def build_child(**overrides):
    base = {
        "externalId": "child-1",
        "firstName": "Ana",
        "lastName": "Lopez",
        "gender": "Female",
        "dateOfBirth": "2015-01-01",
        "communitySfid": "a0vAAAAAAAAAAAAAA",
        "programId": "a0xBBBBBBBBBBBBBB",
        "description": "Bio",
    }
    base.update(overrides)
    return base


class BulkUploadValidatorTests(unittest.TestCase):
    def setUp(self):
        if not SCHEMA.exists():
            self.skipTest("Schema file missing")
        self.validator = BulkUploadValidator(SCHEMA)

    def test_validate_structure_detects_duplicate_external_ids(self):
        children = [build_child(), build_child(firstName="Eva")]

        report = self.validator.validate_structure(children)

        self.assertTrue(any("Duplicate externalId" in msg.message for msg in report.errors))

    def test_validate_structure_warns_missing_photo(self):
        child = build_child(externalId="child-2", photoPath=str(ROOT / "missing.jpg"))

        report = self.validator.validate_structure([child])

        self.assertTrue(report.warnings)

    def test_remote_validation_detects_mismatch(self):
        children = [build_child()]

        class Client:
            @staticmethod
            def get_child_by_external_id(external_id):
                return {
                    "externalId": external_id,
                    "communitySfid": "different",
                    "programId": "a0xBBBBBBBBBBBBBB",
                }

        report = self.validator.validate_with_remote(children, Client())

        self.assertTrue(any("communitySfid" in msg.message for msg in report.errors))

    def test_remote_validation_handles_exceptions(self):
        children = [build_child()]

        class Client:
            @staticmethod
            def get_child_by_external_id(external_id):
                raise RuntimeError("boom")

        report = self.validator.validate_with_remote(children, Client())

        self.assertTrue(report.warnings)


if __name__ == "__main__":
    unittest.main()
