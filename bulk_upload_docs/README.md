# Bridgely Bulk Upload Toolkit

This folder documents the JSON format, validation workflow, and command-line helpers for sending large batches of children to the Bridgely bulk API.

## Workflow

1. **Prepare data** in the JSON format described in `FORMAT.md` (an example is available in `example_students.json`).
2. **Validate locally** before uploading:
   ```bash
   python3 bulk_upload/validate_bulk_upload.py --input path/to/children.json
   ```
   Add `--skip-remote-validation` to limit validation to structural checks only.
3. **Upload** with `upload_students.py` once the validator reports no errors.

## Files

- `FORMAT.md` – detailed documentation with required fields, optional metadata, and examples.
- `student_upload.schema.json` – JSON Schema used by both the validator and automated tests.
- `example_students.json` – ready-to-edit sample payload demonstrating common fields.

## Required Environment

- `BRIDGELY_API_TOKEN` – API token with access to `/causes/bulk` and `/children/profile-picture`.
- Bridgely community + program identifiers (either stored per child in the JSON file or supplied at runtime through CLI flags).

## Optional Dependencies

- [`jsonschema`](https://pypi.org/project/jsonschema/) enables full schema validation (the validator automatically falls back to lightweight built-in checks if it is not installed).

## Helpful Commands

```bash
# Validate + upload in dry-run mode
python3 bulk_upload/validate_bulk_upload.py --input students.json
python3 upload_students.py --execute --input students.json --community-sfid <SFID> --program-id <PROGRAM>
```

Refer to `FORMAT.md` for field-by-field guidance and troubleshooting tips.
