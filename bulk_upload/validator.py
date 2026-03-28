"""Validation helpers for Bridgely bulk uploads."""

from __future__ import annotations

import json
from datetime import datetime
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

try:
    from jsonschema import Draft7Validator  # type: ignore
except ImportError:  # pragma: no cover - optional dependency
    Draft7Validator = None


@dataclass
class ValidationMessage:
    level: str
    message: str
    child_index: Optional[int] = None
    external_id: Optional[str] = None


@dataclass
class ValidationReport:
    errors: List[ValidationMessage] = field(default_factory=list)
    warnings: List[ValidationMessage] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return not self.errors

    def extend(self, other: "ValidationReport") -> None:
        self.errors.extend(other.errors)
        self.warnings.extend(other.warnings)


@dataclass
class SimpleValidationError:
    path: Sequence[str]
    message: str


class BulkUploadValidator:
    """Validates JSON payloads before handing them to the Bridgely uploader."""

    def __init__(self, schema_path: Path | str) -> None:
        self._schema_path = Path(schema_path)
        with self._schema_path.open(encoding="utf-8") as fh:
            self._schema = json.load(fh)
        self._validator = Draft7Validator(self._schema) if Draft7Validator else None

    def load_children(self, input_path: Path | str) -> List[Dict[str, Any]]:
        """Load the JSON input file."""
        with Path(input_path).open(encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and "children" in data:
            children = data["children"]
        elif isinstance(data, list):
            children = data
        else:
            raise ValueError("Input must be a list or a dict with the 'children' key.")

        if not isinstance(children, list):
            raise ValueError("children must be a list of objects.")
        return children

    def validate_structure(
        self,
        children: Iterable[Dict[str, Any]],
        *,
        check_photo_paths: bool = True,
    ) -> ValidationReport:
        """Run schema + lightweight local integrity checks."""
        report = ValidationReport()
        seen_external_ids: dict[str, int] = {}

        for idx, child in enumerate(children):
            external_id = child.get("externalId")
            payload = child or {}
            for error in self._iter_errors(payload):
                pointer = "/".join(str(part) for part in error.path)
                report.errors.append(
                    ValidationMessage(
                        level="error",
                        message=f"{pointer or '<root>'}: {error.message}",
                        child_index=idx,
                        external_id=external_id,
                    )
                )

            if external_id:
                if external_id in seen_external_ids:
                    report.errors.append(
                        ValidationMessage(
                            level="error",
                            message="Duplicate externalId in payload.",
                            child_index=idx,
                            external_id=external_id,
                        )
                    )
                else:
                    seen_external_ids[external_id] = idx
            else:
                report.warnings.append(
                    ValidationMessage(
                        level="warning",
                        message="Missing externalId; the uploader will generate a deterministic UUID.",
                        child_index=idx,
                    )
                )

            if check_photo_paths:
                photo_path = (
                    child.get("photoPath")
                    or child.get("hires_image_path")
                    or child.get("embedded_image_path")
                )
                if photo_path and not Path(photo_path).expanduser().is_file():
                    report.warnings.append(
                        ValidationMessage(
                            level="warning",
                            message=f"Photo path '{photo_path}' does not exist.",
                            child_index=idx,
                            external_id=external_id,
                        )
                    )

        return report

    def _iter_errors(self, payload: Dict[str, Any]):
        if self._validator:
            yield from self._validator.iter_errors(payload)
        else:
            yield from self._manual_validate(payload)

    def _manual_validate(self, payload: Dict[str, Any]):
        required_fields = [
            "firstName",
            "lastName",
            "gender",
            "dateOfBirth",
            "communitySfid",
            "programId",
            "description",
        ]
        for field in required_fields:
            if not payload.get(field):
                yield SimpleValidationError(path=(field,), message=f"'{field}' is a required property")

        gender = payload.get("gender")
        allowed_genders = {"Male", "Female", "Boy", "Girl", "Non-binary", "Other"}
        if gender and gender not in allowed_genders:
            yield SimpleValidationError(path=("gender",), message="Invalid gender value")

        date_value = payload.get("dateOfBirth")
        if date_value and not self._is_iso_date(date_value):
            yield SimpleValidationError(path=("dateOfBirth",), message="dateOfBirth must be YYYY-MM-DD")

        for key in ("communitySfid", "programId"):
            value = payload.get(key)
            if value and not self._valid_sfid(value):
                yield SimpleValidationError(path=(key,), message=f"{key} must be 15-18 alphanumeric characters")

    @staticmethod
    def _is_iso_date(value: str) -> bool:
        if len(value.split("-")) != 3:
            return False
        try:
            datetime.strptime(value, "%Y-%m-%d")
            return True
        except ValueError:
            return False

    @staticmethod
    def _valid_sfid(value: str) -> bool:
        return value.isalnum() and 15 <= len(value) <= 18

    def validate_with_remote(
        self,
        children: Iterable[Dict[str, Any]],
        client,
    ) -> ValidationReport:
        """Use the Bridgely API to verify references."""
        report = ValidationReport()
        for idx, child in enumerate(children):
            external_id = child.get("externalId")
            if not external_id:
                continue
            try:
                remote = client.get_child_by_external_id(external_id)
            except Exception as exc:  # pragma: no cover - network behavior mocked in tests
                report.warnings.append(
                    ValidationMessage(
                        level="warning",
                        message=f"Remote validation failed: {exc}",
                        child_index=idx,
                        external_id=external_id,
                    )
                )
                continue
            if not remote:
                continue

            mismatches = []
            if self._values_differ(child.get("communitySfid"), self._extract(remote, ["communitySfid", "communityId", "community"])):
                mismatches.append("communitySfid")
            if self._values_differ(child.get("programId") or child.get("programLocationName"),
                                   self._extract(remote, ["programId", "programLocationName", "program"])):
                mismatches.append("programId")

            if mismatches:
                report.errors.append(
                    ValidationMessage(
                        level="error",
                        message=f"Remote record exists but fields differ: {', '.join(mismatches)}",
                        child_index=idx,
                        external_id=external_id,
                    )
                )
            else:
                report.warnings.append(
                    ValidationMessage(
                        level="warning",
                        message="Remote child already exists; upload will update the record.",
                        child_index=idx,
                        external_id=external_id,
                    )
                )
        return report

    @staticmethod
    def _extract(record: Dict[str, Any], candidate_keys: Sequence[str]) -> Optional[Any]:
        for key in candidate_keys:
            if key in record and record[key] is not None:
                return record[key]
        return None

    @staticmethod
    def _values_differ(left: Any, right: Any) -> bool:
        if left is None or right is None:
            return False
        return str(left) != str(right)
