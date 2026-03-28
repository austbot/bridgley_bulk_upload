#!/usr/bin/env python3
"""
Upload students to Bridgely via the bulk API.

Usage:
    python3 upload_students.py              # Dry run (default)
    python3 upload_students.py --execute    # Actually upload
    python3 upload_students.py --photos     # Upload photos for already-created children
"""

import argparse
import json
import os
import re
import sqlite3
import sys
import time
import uuid
from pathlib import Path

import requests

BASE_DIR = Path(__file__).resolve().parent
STUDENTS_JSON = BASE_DIR / "students.json"
DB_PATH = BASE_DIR / "students.db"

API_BASE = os.getenv("BRIDGELY_API_BASE", "https://api.pr.bridgely.org/api/v1")
TOKEN = os.getenv("BRIDGELY_API_TOKEN_LEGACY", "Bearer REPLACE_ME")
COMMUNITY_SFID = os.getenv("LEGACY_COMMUNITY_SFID", "REPLACE_COMMUNITY_SFID")
PROGRAM_ID = os.getenv("LEGACY_PROGRAM_ID", "REPLACE_PROGRAM_ID")

HEADERS = {
    "Authorization": TOKEN,
    "Content-Type": "application/json",
}


def fix_pronouns(desc, gender):
    """Fix pronoun mismatches from Google Translate.
    Spanish descriptions are gender-neutral but GT defaults to he/his for girls."""
    if not desc or gender != "Female":
        return desc

    # Replace word-by-word, case-insensitive but preserving surrounding case
    # Order matters: do multi-word replacements first to avoid partial matches
    replacements = [
        # "HE LIVES" -> "SHE LIVES", "HE DOES" -> "SHE DOES", etc.
        (r"\bHE LIVES\b", "SHE LIVES"),
        (r"\bHe lives\b", "She lives"),
        (r"\bhe lives\b", "she lives"),
        (r"\bHE DOES\b", "SHE DOES"),
        (r"\bHe does\b", "She does"),
        (r"\bhe does\b", "she does"),
        (r"\bHE HAS\b", "SHE HAS"),
        (r"\bHe has\b", "She has"),
        (r"\bhe has\b", "she has"),
        (r"\bHE IS\b", "SHE IS"),
        (r"\bHe is\b", "She is"),
        (r"\bhe is\b", "she is"),
        (r"\bHE WANTS\b", "SHE WANTS"),
        (r"\bHe wants\b", "She wants"),
        (r"\bhe wants\b", "she wants"),
        (r"\bHE GROWS\b", "SHE GROWS"),
        (r"\bHe grows\b", "She grows"),
        (r"\bhe grows\b", "she grows"),
        # Standalone pronouns at sentence start
        (r"(?<=[.!?])HE\b", "SHE"),
        (r"(?<=[.!?] )HE\b", "SHE"),
        (r"^HE\b", "SHE"),
        (r"\bHIS MOM\b", "HER MOM"),
        (r"\bHis mom\b", "Her mom"),
        (r"\bhis mom\b", "her mom"),
        (r"\bHIS MOTHER\b", "HER MOTHER"),
        (r"\bHIS DAD\b", "HER DAD"),
        (r"\bHIS FATHER\b", "HER FATHER"),
        (r"\bHIS STEP-DAD\b", "HER STEP-DAD"),
        (r"\bHIS STEPFATHER\b", "HER STEPFATHER"),
        (r"\bHIS PARENTS\b", "HER PARENTS"),
        (r"\bHis parents\b", "Her parents"),
        (r"\bhis parents\b", "her parents"),
        (r"\bHIS GRANDPARENTS\b", "HER GRANDPARENTS"),
        (r"\bHIS GRANDMOTHER\b", "HER GRANDMOTHER"),
        (r"\bHIS UNCLE\b", "HER UNCLE"),
        (r"\bHIS AUNT\b", "HER AUNT"),
        (r"\bHIS GUARDIAN\b", "HER GUARDIAN"),
        (r"\bHIS OWN\b", "HER OWN"),
        (r"\bHis own\b", "Her own"),
        (r"\bhis own\b", "her own"),
        # Remaining standalone HE at odd positions
        (r"\bHE STILL\b", "SHE STILL"),
        (r"\bHe still\b", "She still"),
        (r"\bHE SAYS\b", "SHE SAYS"),
        (r"\bHe says\b", "She says"),
    ]

    for pattern, repl in replacements:
        desc = re.sub(pattern, repl, desc)

    return desc


def load_students():
    with open(STUDENTS_JSON, encoding="utf-8") as f:
        students = json.load(f)

    # Load English translations from SQLite
    conn = sqlite3.connect(str(DB_PATH))
    c = conn.cursor()
    rows = c.execute(
        "SELECT nombre, description_en FROM students"
    ).fetchall()
    conn.close()
    translations = {r[0]: r[1] for r in rows}

    for s in students:
        desc = translations.get(s["nombre"], "")
        s["description_en"] = fix_pronouns(desc, s.get("gender", ""))

    return students


def gender_to_api(gender):
    return "Boy" if gender == "Male" else "Girl"


ASPIRATION_TRANSLATIONS = {
    "ABOGADA": "Lawyer",
    "ABOGADO": "Lawyer",
    "ACTRIZ": "Actress",
    "AMA DE CASA": "Homemaker",
    "APRENDER VARIOS OFICIOS": "Learn various trades",
    "ARQUITECTO": "Architect",
    "ASTRONAUTA": "Astronaut",
    "BAILARINA DE BALLET": "Ballet dancer",
    "BAILARINA DE BALLLET": "Ballet dancer",
    "BIOLOGO MARINO": "Marine biologist",
    "BOMBERO": "Firefighter",
    "BOMBERO O CHEF": "Firefighter or chef",
    "BOXEADOR": "Boxer",
    "CANTANTE": "Singer",
    "CHEF": "Chef",
    "CIENTIFICO": "Scientist",
    "CONSTRUCTOR": "Builder",
    "DENTISTA": "Dentist",
    "DENTISTA O PINTORA": "Dentist or painter",
    "DISEÑADORA DE MODAS": "Fashion designer",
    "DOCTOR": "Doctor",
    "DOCTORA": "Doctor",
    "DOCTORA O VETERINARIA": "Doctor or veterinarian",
    "DOCTORA Y YOUTUBER": "Doctor and YouTuber",
    "ENCARGADO DE UNA TIENDA": "Store manager",
    "ESTILISTA": "Hairstylist",
    "ESTILISTA PROFECIONAL": "Professional hairstylist",
    "EVANGELISTA": "Evangelist",
    "FUTBOLISTA": "Soccer player",
    "FUTBOLISTA PROFESIONAL": "Professional soccer player",
    "INGENIERO": "Engineer",
    "INGENIERO EN MECATRONICA": "Mechatronics engineer",
    "JUGADOR PROFECIONAL DE LA NFL": "Professional NFL player",
    "LICENCIADA": "College graduate",
    "LICENCIADA EN DERECHO": "Law degree",
    "LICENCIADO": "College graduate",
    "MAESTRA": "Teacher",
    "MAESTRO O CHEF": "Teacher or chef",
    "MECANICO": "Mechanic",
    "MEDICO": "Doctor",
    "MEDICO O PORTERO PROFESIONAL": "Doctor or professional goalkeeper",
    "MINERO": "Miner",
    "MODELO": "Model",
    "ODONTOLOGA O VETERINARIA": "Dentist or veterinarian",
    "PASTELERA": "Baker",
    "PEDIATRA": "Pediatrician",
    "POLICIA": "Police officer",
    "POLICIA Y YOUTUBER": "Police officer and YouTuber",
    "PSICOLOGA": "Psychologist",
    "SOLDADO": "Soldier",
    "SPAIDERMAN": "Spider-Man",
    "TENER SU PROPIO NEGICIO": "Own her own business",
    "TENER UN RANCHO Y DEDICARSE A LA GANADERÍA": "Own a ranch and raise cattle",
    "TENER UNA FLORERIA": "Own a flower shop",
    "TRABAJAR DONDE SU PAPA TRABAJA": "Work where his dad works",
    "VETERINARIA": "Veterinarian",
    "VETERINARIO": "Veterinarian",
}


def _translate_aspiration(spanish):
    """Translate a Spanish aspiration to English."""
    if not spanish:
        return None
    key = spanish.upper().strip()
    return ASPIRATION_TRANSLATIONS.get(key, spanish.title())


def parse_description(desc):
    """Extract structured fields from the Spanish description text."""
    if not desc:
        return {}

    upper = desc.upper()
    # Normalize whitespace
    upper = re.sub(r"\s+", " ", upper).strip()
    result = {}

    # --- What do you want to be when you grow up ---
    # Handle typos: GRADE->GRANDE, CUAND->CUANDO, QUERE/QUIER->QUIERE, SER+word merged
    norm = upper
    norm = re.sub(r"CUANDO SEA GRADE\b", "CUANDO SEA GRANDE", norm)
    norm = re.sub(r"CUAND SEA GRANDE", "CUANDO SEA GRANDE", norm)
    norm = re.sub(r"QUIER[EA]?\s+SER", "QUIERE SER", norm)
    norm = re.sub(r"QUERE\s+SER", "QUIERE SER", norm)
    norm = re.sub(r"QUIERE\s+SER(\w)", r"QUIERE SER \1", norm)  # fix merged "SERPOLICIA"

    m = re.search(
        r"(?:CUANDO SEA GRANDE |DE GRANDE )QUIERE SER\s+(.+?)(?:\.|,|\s+VIVE\b|\s+TIENE\b|\s+NO\b|\s+DE\s+PAPAS\b|$)",
        norm,
    )
    if m:
        aspiration = m.group(1).strip().rstrip(".,")
        # Skip if the "aspiration" is actually the next clause or empty
        if (aspiration and len(aspiration) > 3
                and not aspiration.startswith("VIVE")):
            result["whatDoYouWantToBeWhenYouGrowUp"] = _translate_aspiration(aspiration)

    # Also catch "QUIERE TENER/TRABAJAR/APRENDER" forms
    if "whatDoYouWantToBeWhenYouGrowUp" not in result:
        m = re.search(
            r"(?:CUANDO SEA GRANDE |DE GRANDE )QUIERE\s+(.+?)(?:\.|,|\s+VIVE\b|\s+TIENE\b|\s+NO\b|$)",
            norm,
        )
        if m:
            aspiration = m.group(1).strip().rstrip(".,")
            if (aspiration and len(aspiration) > 3
                    and not aspiration.startswith("VIVE")
                    and not aspiration.startswith("SER ")):
                result["whatDoYouWantToBeWhenYouGrowUp"] = _translate_aspiration(aspiration)

    # Special case: doesn't know yet
    if "whatDoYouWantToBeWhenYouGrowUp" not in result:
        if re.search(r"NO SABE QUE QUIERE SER", norm):
            result["whatDoYouWantToBeWhenYouGrowUp"] = "Doesn't know yet"

    # --- I live with ---
    m = re.search(r"VIVE\s+CON\s+(.+?)(?:\.|,|\s+TIENE\b|\s+NO\b|\s+Y\s+TIENE\b|$)", upper)
    if m:
        raw_live = m.group(1).strip().rstrip(".,")
        live_with = _translate_live_with(raw_live)
        if live_with:
            result["iLiveWith"] = live_with

    # --- Siblings ---
    # Match HERMANO/HERMANA/HERMANOS/HERMANAS and typos like HEMANA, HEMRANO
    m = re.search(r"TIENE\s*(\d+)\s*HE[RM]+AN", upper)
    if m:
        result["siblings"] = m.group(1)
    elif re.search(r"TI[ER]+NE\s+(\d+)\s*HE[RM]+AN", upper):
        m = re.search(r"TI[ER]+NE\s+(\d+)\s*HE[RM]+AN", upper)
        result["siblings"] = m.group(1)
    elif re.search(r"TIENE\s+UN[AO]?\s+HE[RM]+AN", upper):
        result["siblings"] = "1"
    elif re.search(r"NO TIENE HERMANOS|NO HERMANOS", upper):
        result["siblings"] = "0"

    # --- Disability ---
    has_disability = False
    disability_desc = ""

    if re.search(r"ES AUTISTA", upper):
        has_disability = True
        disability_desc = "Autism"
    elif re.search(r"ASPERGER", upper):
        has_disability = True
        disability_desc = "Neurodivergent (Asperger's, ADHD)"
    elif re.search(r"SINDROME DE OPOCISION|TOD:", upper):
        has_disability = True
        disability_desc = "ODD (Oppositional Defiant Disorder)"
    elif re.search(r"TDH COMBINADO", upper):
        has_disability = True
        disability_desc = "ADHD combined with emotional comorbidity"
    elif re.search(r"TRANSTORNO DE DEFICIT DE ATENCI.+TIPO MIXTA", upper):
        has_disability = True
        disability_desc = "ADHD (mixed type)"
    elif re.search(r"TDAH|TDH|DEFICIT DE ATENCI", upper):
        has_disability = True
        disability_desc = "ADHD"
    elif re.search(r"LE FALLA LA VISTA", upper):
        has_disability = True
        disability_desc = "Vision problems (pending diagnosis)"
    elif re.search(r"CUENTA CON DISCAPACIDAD", upper) and not re.search(r"NO\s+CUENTA", upper):
        has_disability = True
        disability_desc = "Has disability (unspecified)"

    result["disabilityOrHealthIssue"] = has_disability
    if disability_desc:
        result["describeTheDisabilityOrHealthIssue"] = disability_desc

    return result


def _translate_live_with(raw):
    """Convert Spanish 'lives with' text to one of the API-allowed values:
    Both biological parents, Father only, Mother only, Father & stepmother,
    Mother & stepfather, Stepfather only, Stepmother only, Other"""
    u = raw.upper().strip()
    u = re.sub(r"\s+", " ", u)

    # Both parents variants
    if re.match(r"(SUS\s+)?PAP[AÁ]S$|PADRES$|(SUS\s+)?PAPAS$", u):
        return "Both biological parents"
    if re.search(r"PAP[AÁ]\s+Y\s+MAM[AÁ]|MAM[AÁ]\s+Y\s+PAP[AÁ]|PAPA\s+Y\s+MAMA|MAMA\s+Y\s+PAPA", u):
        return "Both biological parents"
    if re.search(r"MAM[AÁ]\s*,\s*PAP[AÁ]|PAP[AÁ]\s*,\s*MAM[AÁ]", u):
        return "Both biological parents"

    # Mother & stepfather
    if re.search(r"MAM[AÁ].*PADRA?STRO|MAMA.*PADRA?STRO|MAMA.*PADRA?STO", u):
        return "Mother & stepfather"

    # Mother only
    if re.match(r"(SU\s+)?MAM[AÁ]$|MAMA$", u) or re.match(r"(SU\s+)?MAM[AÁ]\b", u):
        return "Mother only"

    # Father only
    if re.match(r"(SU\s+)?PAP[AÁ]$|PAPA$", u):
        return "Father only"

    # Everything else -> Other (grandparents, aunts, uncles, guardians, etc.)
    return "Other"


def fix_birthdate(birthdate):
    """Fix obviously wrong years (e.g. 2219 -> 2019, 219 -> 2019).
    For missing dates, use a placeholder (2015-01-01) so the API accepts it."""
    if not birthdate:
        print(f"  [DATE FIX] empty -> 2015-01-01 (placeholder)")
        return "2015-01-01"
    parts = birthdate.split("-")
    if len(parts) != 3:
        return birthdate
    year = int(parts[0])
    if year > 2026:
        # e.g. 2219 -> 2019 (subtract 200), or 2119 -> 2019 (subtract 100)
        while year > 2026:
            year -= 200 if year > 2100 else 100
        parts[0] = str(year)
        print(f"  [DATE FIX] {birthdate} -> {'-'.join(parts)}")
    elif year < 100:
        # e.g. 19 -> 2019
        parts[0] = str(2000 + year)
        print(f"  [DATE FIX] {birthdate} -> {'-'.join(parts)}")
    return "-".join(parts)


def build_child_payload(student, ext_id):
    first = student.get("firstName", "").title()
    middle = student.get("middleName", "").title()
    last = student.get("lastName", "").title()

    name_parts = [first]
    if middle:
        name_parts.append(middle)
    if last:
        name_parts.append(last)
    name = " ".join(name_parts)

    desc = student.get("description_en", "")
    birthdate = fix_birthdate(student.get("birthdate", ""))

    # Parse structured fields from Spanish description
    parsed = parse_description(student.get("descripcion", ""))

    payload = {
        "externalId": ext_id,
        "name": name,
        "gender": gender_to_api(student.get("gender", "Male")),
        "dateOfBirth": birthdate,
        "birthMonth": student.get("birthMonth"),
        "attendSchool": student.get("attendSchool", True),
        "communitySfid": COMMUNITY_SFID,
        "programLocationName": PROGRAM_ID,
        "description": desc,
        "status": "CF Approved",
    }

    # Bulk API uses these field names (from decompiled sync payload mapping)
    if parsed.get("whatDoYouWantToBeWhenYouGrowUp"):
        payload["aimWhenGrowUp"] = parsed["whatDoYouWantToBeWhenYouGrowUp"]
    if parsed.get("iLiveWith"):
        payload["liveWith"] = parsed["iLiveWith"]
    if parsed.get("siblings") is not None:
        sib = parsed["siblings"]
        payload["siblingsNumber"] = "None" if sib == "0" else sib
    if parsed.get("disabilityOrHealthIssue"):
        payload["healthIssues"] = True
    if parsed.get("describeTheDisabilityOrHealthIssue"):
        payload["healthIssueDescription"] = parsed["describeTheDisabilityOrHealthIssue"]

    return payload


def upload_batch(children_payloads, dry_run=True):
    """Upload a batch of children. The /causes/bulk endpoint is an upsert -
    children with existing externalIds will be updated, not duplicated."""
    payload = {
        "children": children_payloads,
        "initiatives": [],
        "campaigns": [],
    }

    if dry_run:
        print(f"  [DRY RUN] Would upload {len(children_payloads)} children")
        print(f"  Sample: {json.dumps(children_payloads[0], indent=2)[:500]}")
        return {"status": "dry_run"}

    try:
        resp = requests.post(
            f"{API_BASE}/causes/bulk",
            headers=HEADERS,
            json=payload,
            timeout=60,
        )
        resp.raise_for_status()
        return resp.json()
    except requests.exceptions.HTTPError as e:
        print(f"    HTTP ERROR: {e}")
        print(f"    Response: {resp.text[:500]}")
        return {"status": "error", "error": str(e)}
    except Exception as e:
        print(f"    ERROR: {e}")
        return {"status": "error", "error": str(e)}


def upload_photo(external_id, photo_path, dry_run=True):
    """Upload a profile photo. Safe to re-run - overwrites existing photo."""
    if dry_run:
        print(f"    [DRY RUN] Would upload photo: {photo_path}")
        return {"status": "dry_run"}

    with open(photo_path, "rb") as f:
        resp = requests.patch(
            f"{API_BASE}/children/profile-picture",
            headers={"Authorization": TOKEN},
            files={"profilePicture": (Path(photo_path).name, f, "image/jpeg")},
            data={
                "externalId": external_id,
                "program": PROGRAM_ID,
            },
            timeout=30,
        )
    resp.raise_for_status()
    return resp.json()


def main():
    parser = argparse.ArgumentParser(description="Upload students to Bridgely")
    parser.add_argument("--execute", action="store_true", help="Actually upload (default is dry run)")
    parser.add_argument("--photos", action="store_true", help="Skip Phase 1, only upload photos")
    parser.add_argument("--data-only", action="store_true", help="Skip Phase 2, only upsert child data")
    parser.add_argument("--batch-size", type=int, default=10, help="Batch size for bulk upload")
    args = parser.parse_args()

    dry_run = not args.execute
    students = load_students()
    print(f"Loaded {len(students)} students")

    if dry_run:
        print("=" * 50)
        print("DRY RUN MODE - no data will be uploaded")
        print("Use --execute to actually upload")
        print("=" * 50)

    # Generate stable UUIDs based on student name (so re-runs are idempotent)
    ext_ids = {}
    for s in students:
        ext_ids[s["nombre"]] = str(uuid.uuid5(uuid.NAMESPACE_DNS, s["nombre"]))

    if not args.photos:
        # Phase 1: Create/update children in batches (upsert - safe to re-run)
        print(f"\nPhase 1: Upserting {len(students)} children (batch size: {args.batch_size})")
        success = 0
        errors = 0
        for i in range(0, len(students), args.batch_size):
            batch = students[i : i + args.batch_size]
            payloads = [
                build_child_payload(s, ext_ids[s["nombre"]]) for s in batch
            ]

            batch_num = i // args.batch_size + 1
            print(f"\n  Batch {batch_num}: {len(payloads)} children")
            result = upload_batch(payloads, dry_run=dry_run)

            if not dry_run:
                if result.get("status") == "success":
                    causes = result.get("causes", {}).get("children", [])
                    for j, c in enumerate(causes):
                        student_name = batch[j]["nombre"]
                        child_status = c.get("status", "unknown")
                        if child_status == "success":
                            success += 1
                            print(f"    OK: {student_name}")
                        else:
                            errors += 1
                            err = c.get("data", {}).get("error", c.get("message", "unknown"))
                            print(f"    FAIL: {student_name} -> {err}")
                elif result.get("status") == "error":
                    errors += len(payloads)
                    for s in batch:
                        print(f"    FAIL: {s['nombre']} -> batch error")
                else:
                    # Unknown response format - log it
                    print(f"    UNEXPECTED RESPONSE: {json.dumps(result)[:500]}")
                    success += len(payloads)
            else:
                success += len(payloads)

            if not dry_run:
                time.sleep(1)

        print(f"\nPhase 1 complete: {success} upserted, {errors} errors")

    if args.data_only:
        # Save external ID mapping and exit
        mapping = {s["nombre"]: ext_ids[s["nombre"]] for s in students}
        mapping_path = BASE_DIR / "external_id_mapping.json"
        with open(mapping_path, "w", encoding="utf-8") as f:
            json.dump(mapping, f, indent=2, ensure_ascii=False)
        print(f"\nExternal ID mapping saved to {mapping_path}")
        return

    # Phase 2: Upload photos
    print(f"\nPhase 2: Uploading photos")
    photo_success = 0
    photo_errors = 0
    photo_skip = 0

    for s in students:
        ext_id = ext_ids[s["nombre"]]
        # Prefer hi-res, fall back to embedded
        photo_path = s.get("hires_image_path") or s.get("embedded_image_path")
        if not photo_path or not Path(photo_path).exists():
            photo_skip += 1
            continue

        print(f"  {s['nombre']}: {Path(photo_path).name}")
        try:
            result = upload_photo(ext_id, photo_path, dry_run=dry_run)
            if not dry_run:
                if result.get("status") == "success":
                    photo_success += 1
                else:
                    photo_errors += 1
                    print(f"    ERROR: {result}")
                time.sleep(0.5)
            else:
                photo_success += 1
        except Exception as e:
            photo_errors += 1
            print(f"    ERROR: {e}")

    print(f"\nPhase 2 complete: {photo_success} photos, {photo_errors} errors, {photo_skip} skipped")

    # Save external ID mapping
    mapping = {s["nombre"]: ext_ids[s["nombre"]] for s in students}
    mapping_path = BASE_DIR / "external_id_mapping.json"
    with open(mapping_path, "w", encoding="utf-8") as f:
        json.dump(mapping, f, indent=2, ensure_ascii=False)
    print(f"\nExternal ID mapping saved to {mapping_path}")


if __name__ == "__main__":
    main()
