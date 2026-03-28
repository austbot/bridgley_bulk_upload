#!/usr/bin/env python3
"""CLI helper to validate Bridgely bulk upload files before running upload_students.py."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from bridgely_client import BridgelyClient, BridgelyClientConfig
from bulk_upload import BulkUploadValidator

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SCHEMA = BASE_DIR / "bulk_upload_docs" / "student_upload.schema.json"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate Bridgely bulk upload payloads.")
    parser.add_argument("--input", "-i", type=Path, default=BASE_DIR / "students.json", help="JSON file to validate.")
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA, help="Path to the JSON schema.")
    parser.add_argument(
        "--skip-remote-validation",
        action="store_true",
        help="Skip remote Bridgely API checks (structure-only validation).",
    )
    parser.add_argument("--api-base", default="https://api.pr.bridgely.org/api/v1", help="Bridgely API base URL.")
    parser.add_argument("--token", help="API token (defaults to BRIDGELY_API_TOKEN env var).")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    validator = BulkUploadValidator(args.schema)
    children = validator.load_children(args.input)

    report = validator.validate_structure(children)
    _print_report("Local validation", report)

    token = args.token or os.getenv("BRIDGELY_API_TOKEN")
    if not args.skip_remote_validation and token:
        client = BridgelyClient(
            BridgelyClientConfig(
                base_url=args.api_base,
                token=f"Bearer {token}" if not token.startswith("Bearer") else token,
            )
        )
        remote_report = validator.validate_with_remote(children, client)
        _print_report("Remote validation", remote_report)
        report.extend(remote_report)
    elif not args.skip_remote_validation:
        print("⚠️  BRIDGELY_API_TOKEN not provided; skipping remote validation.")

    if report.errors:
        print(f"\nValidation failed with {len(report.errors)} error(s).")
        return 1
    print("\nValidation passed.")
    return 0


def _print_report(title: str, report) -> None:
    print(f"\n{title}")
    print("-" * len(title))
    for bucket_name, bucket in (("Errors", report.errors), ("Warnings", report.warnings)):
        if not bucket:
            continue
        print(f"\n{bucket_name}:")
        for msg in bucket:
            idx = "?" if msg.child_index is None else msg.child_index
            parts = [f"child #{idx}"]
            if msg.external_id:
                parts.append(f"externalId={msg.external_id}")
            location = "[" + " | ".join(parts) + "]"
            print(f"  - {location} {msg.message}")


if __name__ == "__main__":
    sys.exit(main())
