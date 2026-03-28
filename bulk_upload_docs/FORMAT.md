# Bulk Upload JSON Format

The uploader accepts either:

1. A **JSON array** of child objects, or
2. A JSON object with a top-level `children` array.

Every child entry must follow the schema defined in `student_upload.schema.json`. The table below summarizes the most important fields.

## Required Fields

| Field | Type | Notes |
| --- | --- | --- |
| `firstName` | string | Plain text, no formatting is added automatically. |
| `lastName` | string | Combine all surnames here if needed. |
| `gender` | string | Accepted values: `Male`, `Female`, `Boy`, `Girl`, `Non-binary`, `Other`. The uploader converts them to Bridgely’s expected values. |
| `dateOfBirth` | string (YYYY-MM-DD) | Must be a valid ISO date. |
| `communitySfid` | string | Salesforce community identifier (15 or 18 characters). Can also be supplied via the `--community-sfid` CLI flag. |
| `programId` | string | Bridgely program identifier. Can also be supplied via the `--program-id` CLI flag. |
| `description` | string | Final public copy; no translation or pronoun fixing is performed. |

## Optional Fields

| Field | Type | Purpose |
| --- | --- | --- |
| `externalId` | string | If omitted, the uploader deterministically generates a UUID5 from the child’s full name. |
| `middleName` | string | Included when available. |
| `birthMonth` | integer 1-12 | Used for reporting inside Bridgely dashboards. |
| `attendSchool` | boolean | Defaults to `true`. |
| `status` | string | Defaults to `CF Approved`. |
| `photoPath` | string | Relative or absolute path to the profile photo that should be uploaded/updated. |
| `tags` | array[string] | Free-form tags that will be upserted through the bulk API. |
| `customFields` | object | Key/value map for any additional Bridgely bulk payload fields (`aimWhenGrowUp`, `liveWith`, etc.). These keys are merged directly into the upload payload. |

## Photos

Set `photoPath` to a JPG (preferred) or PNG file. If both `photoPath` and the legacy fields `hires_image_path` / `embedded_image_path` exist, `photoPath` takes precedence.

## Validation

- Run `python3 bulk_upload/validate_bulk_upload.py` to perform JSON Schema validation, catch duplicate `externalId` values, and (optionally) check existing children through the Bridgely API.
- Structural validation works offline. Remote validation requires a valid `BRIDGELY_API_TOKEN` and network access to the Bridgely API.

## Example Object

```json
{
  "firstName": "María",
  "lastName": "Ortiz Santos",
  "gender": "Female",
  "dateOfBirth": "2015-04-21",
  "communitySfid": "a0vVT00000Rh3CnYAJ",
  "programId": "a0xVT000007jBrJYAU",
  "description": "María loves science and wants to become a veterinarian.",
  "attendSchool": true,
  "photoPath": "photos/maria_ortiz.jpg",
  "customFields": {
    "liveWith": "Mother & stepfather",
    "siblingsNumber": "3"
  }
}
```
