#!/usr/bin/env python3
"""Generalized Bridgely bulk uploader."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from bridgely_client import BridgelyClient, BridgelyClientConfig
from bulk_upload import BulkUploadValidator, ValidationReport

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT = BASE_DIR / "students.json"
DEFAULT_CACHE_DB = BASE_DIR / "upload_cache.db"
DEFAULT_SCHEMA = BASE_DIR / "bulk_upload_docs" / "student_upload.schema.json"
DEFAULT_API_BASE = "https://api.pr.bridgely.org/api/v1"


class UploadCache:
    def __init__(self, db_path: Path) -> None:
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._path)
        self._ensure_schema()

    def close(self) -> None:
        self._conn.close()

    def _ensure_schema(self) -> None:
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS uploads (
                    external_id TEXT PRIMARY KEY,
                    payload_hash TEXT NOT NULL,
                    photo_hash TEXT,
                    last_uploaded_at TEXT,
                    last_photo_uploaded_at TEXT
                )
                """
            )

    def get(self, external_id: str) -> Optional[Dict[str, Optional[str]]]:
        cur = self._conn.execute(
            "SELECT payload_hash, photo_hash FROM uploads WHERE external_id = ?",
            (external_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        return {"payload_hash": row[0], "photo_hash": row[1]}

    def update_payload(self, external_id: str, payload_hash: str) -> None:
        timestamp = datetime.now(timezone.utc).isoformat()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO uploads (external_id, payload_hash, last_uploaded_at)
                VALUES (?, ?, ?)
                ON CONFLICT(external_id) DO UPDATE SET
                    payload_hash=excluded.payload_hash,
                    last_uploaded_at=excluded.last_uploaded_at
                """,
                (external_id, payload_hash, timestamp),
            )

    def update_photo(self, external_id: str, photo_hash: str) -> None:
        timestamp = datetime.now(timezone.utc).isoformat()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO uploads (external_id, payload_hash, photo_hash, last_photo_uploaded_at)
                VALUES (?, '', ?, ?)
                ON CONFLICT(external_id) DO UPDATE SET
                    photo_hash=excluded.photo_hash,
                    last_photo_uploaded_at=excluded.last_photo_uploaded_at
                """,
                (external_id, photo_hash, timestamp),
            )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Upload children to Bridgely via the bulk API")
    parser.add_argument("--input", "-i", type=Path, default=DEFAULT_INPUT, help="Path to structured students JSON file")
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA, help="Path to the JSON schema")
    parser.add_argument("--cache-db", type=Path, default=DEFAULT_CACHE_DB, help="Path to the SQLite cache database")
    parser.add_argument("--batch-size", type=int, default=10, help="Number of children per bulk batch")
    parser.add_argument("--community-sfid", help="Fallback community SFID if not provided per child")
    parser.add_argument("--program-id", help="Fallback program ID if not provided per child")
    parser.add_argument("--api-base", default=DEFAULT_API_BASE, help="Bridgely API base URL")
    parser.add_argument("--token", help="Bridgely API token (defaults to BRIDGELY_API_TOKEN env var)")
    parser.add_argument("--execute", action="store_true", help="Perform writes (default is dry run)")
    parser.add_argument("--photos", action="store_true", help="Upload photos only (skip Phase 1)")
    parser.add_argument("--data-only", action="store_true", help="Skip photo uploads (Phase 2)")
    parser.add_argument("--skip-remote-validation", action="store_true", help="Skip Bridgely API validation calls")
    parser.add_argument("--force", action="store_true", help="Ignore the SQLite cache and upload all records/photos")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.photos and args.data_only:
        print("Cannot use --photos and --data-only simultaneously.", file=sys.stderr)
        sys.exit(2)

    token = args.token or os.getenv("BRIDGELY_API_TOKEN")
    needs_token = args.execute or not args.skip_remote_validation
    if needs_token and not token:
        print("BRIDGELY_API_TOKEN is required for uploads or remote validation.", file=sys.stderr)
        sys.exit(2)

    auth_header = None
    if token:
        auth_header = token if token.startswith("Bearer ") else f"Bearer {token}"

    validator = BulkUploadValidator(args.schema)
    children = validator.load_children(args.input)
    apply_defaults(children, args.community_sfid, args.program_id)

    structure_report = validator.validate_structure(children)
    print_report("Local validation", structure_report)
    if structure_report.errors:
        sys.exit(1)

    client: Optional[BridgelyClient] = None
    if auth_header and (args.execute or not args.skip_remote_validation):
        client = BridgelyClient(BridgelyClientConfig(base_url=args.api_base, token=auth_header))

    if not args.skip_remote_validation:
        remote_report = validator.validate_with_remote(children, client)
        print_report("Remote validation", remote_report)
        if remote_report.errors:
            sys.exit(1)

    dry_run = not args.execute
    cache = UploadCache(args.cache_db)
    try:
        external_id_map = ensure_external_ids(children)
        if not args.photos:
            run_data_phase(children, cache, client, dry_run, args.batch_size, args.force)
        if not args.data_only:
            run_photo_phase(children, cache, client, dry_run, args.force)
    finally:
        cache.close()

    mapping_path = BASE_DIR / "external_id_mapping.json"
    with mapping_path.open("w", encoding="utf-8") as fh:
        json.dump(external_id_map, fh, indent=2, ensure_ascii=False)
    print(f"\nExternal ID mapping saved to {mapping_path}")


def run_data_phase(
    children: Iterable[Dict[str, Any]],
    cache: UploadCache,
    client: Optional[BridgelyClient],
    dry_run: bool,
    batch_size: int,
    force: bool,
) -> None:
    print(f"\nPhase 1: Upserting children (batch size: {batch_size})")
    pending: List[Dict[str, Any]] = []
    payload_hashes: Dict[str, str] = {}
    skipped = 0

    for child in children:
        payload = build_child_payload(child)
        payload_hash = hash_payload(payload)
        payload_hashes[payload["externalId"]] = payload_hash
        cached = cache.get(payload["externalId"])
        if not force and cached and cached.get("payload_hash") == payload_hash:
            skipped += 1
            continue
        pending.append(payload)

    if not pending:
        print("  No changes detected; nothing to upload.")
        if skipped:
            print(f"  {skipped} children already matched cached payloads.")
        return

    success = 0
    failures = 0

    for batch in chunked(pending, batch_size):
        print(f"\n  Batch ({len(batch)} children)")
        if dry_run:
            print(f"    [DRY RUN] Sample payload: {json.dumps(batch[0], indent=2)[:400]}")
            success += len(batch)
            continue
        if client is None:
            raise RuntimeError("API client is required for execution mode.")
        try:
            response = client.bulk_upsert_children(batch)
            results = interpret_bulk_response(response, batch)
        except Exception as exc:  # pragma: no cover - network errors mocked in tests
            print(f"    ERROR: {exc}")
            results = [False] * len(batch)
        for payload, ok in zip(batch, results):
            if ok:
                cache.update_payload(payload["externalId"], payload_hashes[payload["externalId"]])
                success += 1
            else:
                failures += 1
        time.sleep(0.25)

    print(f"\nPhase 1 complete: {success} successes, {failures} errors, {skipped} skipped")


def run_photo_phase(
    children: Iterable[Dict[str, Any]],
    cache: UploadCache,
    client: Optional[BridgelyClient],
    dry_run: bool,
    force: bool,
) -> None:
    print("\nPhase 2: Uploading photos")
    uploads: List[Dict[str, Any]] = []
    skipped = 0

    for child in children:
        photo_path = resolve_photo_path(child)
        if not photo_path:
            continue
        photo_hash = hash_file(photo_path)
        cached = cache.get(child["externalId"])
        if not force and cached and cached.get("photo_hash") == photo_hash:
            skipped += 1
            continue
        uploads.append({
            "externalId": child["externalId"],
            "programId": child.get("programId"),
            "photo_path": photo_path,
            "photo_hash": photo_hash,
        })

    if not uploads:
        print("  No photos to upload.")
        if skipped:
            print(f"  {skipped} photos already up to date.")
        return

    success = 0
    failures = 0

    for entry in uploads:
        if not entry["programId"]:
            print(f"  SKIP {entry['externalId']}: missing programId")
            failures += 1
            continue
        if dry_run:
            print(f"  [DRY RUN] Would upload {entry['photo_path']} for {entry['externalId']}")
            success += 1
            continue
        if client is None:
            raise RuntimeError("API client is required for execution mode.")
        try:
            client.upload_profile_photo(
                external_id=entry["externalId"],
                program_id=entry["programId"],
                photo_path=str(entry["photo_path"]),
            )
            cache.update_photo(entry["externalId"], entry["photo_hash"])
            success += 1
        except Exception as exc:  # pragma: no cover - network errors mocked in tests
            failures += 1
            print(f"  ERROR uploading {entry['externalId']}: {exc}")
        time.sleep(0.2)

    print(f"\nPhase 2 complete: {success} successes, {failures} errors, {skipped} skipped")


def apply_defaults(children: Iterable[Dict[str, Any]], community_sfid: Optional[str], program_id: Optional[str]) -> None:
    for child in children:
        if community_sfid and not child.get("communitySfid"):
            child["communitySfid"] = community_sfid
        if program_id and not child.get("programId"):
            child["programId"] = program_id
        if not child.get("dateOfBirth") and child.get("birthdate"):
            child["dateOfBirth"] = child["birthdate"]
        if not child.get("description"):
            for key in ("description_en", "descripcion"):
                if child.get(key):
                    child["description"] = child[key]
                    break


def ensure_external_ids(children: Iterable[Dict[str, Any]]) -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    for child in children:
        ext_id = child.get("externalId") or generate_external_id(child)
        child["externalId"] = ext_id
        label = child.get("nombre") or child.get("name") or ext_id
        mapping[label] = ext_id
    return mapping


def generate_external_id(child: Dict[str, Any]) -> str:
    name_hint = " ".join(
        filter(
            None,
            [
                child.get("firstName"),
                child.get("middleName"),
                child.get("lastName"),
                child.get("nombre"),
            ],
        )
    )
    if name_hint:
        return str(uuid.uuid5(uuid.NAMESPACE_DNS, name_hint.lower()))
    return str(uuid.uuid4())


def build_child_payload(child: Dict[str, Any]) -> Dict[str, Any]:
    first = (child.get("firstName") or "").strip().title()
    middle = (child.get("middleName") or "").strip().title()
    last = (child.get("lastName") or "").strip().title()
    parts = [p for p in [first, middle, last] if p]
    name = " ".join(parts) or child.get("nombre") or child["externalId"]

    payload: Dict[str, Any] = {
        "externalId": child["externalId"],
        "name": name,
        "gender": normalize_gender(child.get("gender")),
        "dateOfBirth": child.get("dateOfBirth") or child.get("birthdate"),
        "communitySfid": child.get("communitySfid"),
        "programLocationName": child.get("programId"),
        "description": resolve_description(child),
        "attendSchool": child.get("attendSchool", True),
        "status": child.get("status", "CF Approved"),
    }

    if child.get("birthMonth"):
        payload["birthMonth"] = child["birthMonth"]
    if child.get("tags"):
        payload["tags"] = child["tags"]
    custom_fields = child.get("customFields") or {}
    payload.update(custom_fields)

    return payload


def resolve_description(child: Dict[str, Any]) -> str:
    for key in ("description", "description_en", "descripcion"):
        if child.get(key):
            return child[key]
    return ""


def normalize_gender(value: Optional[str]) -> str:
    if not value:
        return "Unknown"
    normalized = value.strip().lower()
    if normalized in {"male", "m", "boy"}:
        return "Boy"
    if normalized in {"female", "f", "girl"}:
        return "Girl"
    return value.title()


def resolve_photo_path(child: Dict[str, Any]) -> Optional[Path]:
    for key in ("photoPath", "hires_image_path", "embedded_image_path"):
        candidate = child.get(key)
        if candidate:
            path = Path(candidate)
            if path.exists():
                return path
    return None


def chunked(items: Sequence[Dict[str, Any]], size: int) -> Iterable[List[Dict[str, Any]]]:
    chunk: List[Dict[str, Any]] = []
    for item in items:
        chunk.append(item)
        if len(chunk) == size:
            yield chunk
            chunk = []
    if chunk:
        yield chunk


def interpret_bulk_response(response: Dict[str, Any], batch: Sequence[Dict[str, Any]]) -> List[bool]:
    results: List[bool] = []
    causes = response.get("causes", {}).get("children") if isinstance(response, dict) else None
    if isinstance(causes, list) and len(causes) == len(batch):
        for payload, entry in zip(batch, causes):
            status = entry.get("status")
            if status == "success":
                results.append(True)
            else:
                message = entry.get("data", {}).get("error") or entry.get("message") or status or "unknown error"
                print(f"    FAIL {payload['externalId']}: {message}")
                results.append(False)
        return results

    status = response.get("status") if isinstance(response, dict) else None
    if status == "success":
        return [True] * len(batch)

    print(f"    FAIL batch: {json.dumps(response, default=str)[:400]}")
    return [False] * len(batch)


def hash_payload(payload: Dict[str, Any]) -> str:
    data = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(8192), b""):
            digest.update(chunk)
    return digest.hexdigest()


def print_report(title: str, report: ValidationReport) -> None:
    print(f"\n{title}")
    print("-" * len(title))
    for bucket_name, bucket in (("Errors", report.errors), ("Warnings", report.warnings)):
        if not bucket:
            continue
        print(f"\n{bucket_name}:")
        for msg in bucket:
            idx = "?" if msg.child_index is None else msg.child_index
            location = f"[child #{idx}"
            if msg.external_id:
                location += f" | externalId={msg.external_id}"
            location += "]"
            print(f"  - {location} {msg.message}")


if __name__ == "__main__":
    main()
