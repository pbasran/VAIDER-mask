"""VAIDER-mask self-test. Builds synthetic CT/RT patients and synthetic radiographs in a temporary folder, runs the engine with default
settings (CT mode, then X-ray mode, then ultrasound mode), and checks the output independently of the engine's own verification.
Nothing outside the temporary folder is touched.
Usage:  python selftest.py            (prints PASS/FAIL per check; exit code 0 only if all pass)
        python selftest.py --keep     (keep the temporary folder to inspect it)"""
import csv, json, re, sys, shutil, tempfile
import numpy as np
from collections import Counter
from pathlib import Path
import pydicom
import core, make_test_data, make_xray_test_data, make_us_test_data

ID_KW = {"PatientName", "PatientID", "ResponsiblePerson", "InstitutionName", "InstitutionalDepartmentName", "InstitutionAddress", "StationName",
         "OperatorsName", "PerformingPhysicianName", "ReferringPhysicianName", "AccessionNumber", "DeviceSerialNumber", "PatientAddress",
         "PatientTelephoneNumbers", "PlateID", "CassetteID", "DetectorID", "PerformedStationName", "PerformedLocation"}
SKIP_FIELDS = {"ROIName", "ROIObservationLabel"}          # structure names are kept on purpose
ALLOWED_META = {"FileMetaInformationGroupLength", "FileMetaInformationVersion", "MediaStorageSOPClassUID", "MediaStorageSOPInstanceUID",
                "TransferSyntaxUID", "ImplementationClassUID", "ImplementationVersionName"}
results = []
def check(name, ok, detail=""):
    results.append(bool(ok)); print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   ({detail})" if detail and not ok else ""))

def source_identifiers(src):
    words, uids = set(), set()
    for f in src.rglob("*"):
        if not f.is_file() or f.suffix in (".txt", ".json"): continue
        ds = pydicom.dcmread(f, force=True)
        for el in ds.iterall():
            if el.keyword in ID_KW and el.value:
                for w in re.split(r"[\^\s,;/_.]+", str(el.value)):
                    if len(w) >= 3: words.add(w)
            if el.VR == "UI" and el.value and not str(el.value).startswith("1.2.840.10008."): uids.add(str(el.value))
    return words, uids

def check_output(out, words, uids):
    """Checks every output file: identifiers in any tag (nested and file header), original UIDs, header contents, file format, file names."""
    files = sorted((out / "DEID_DATA").rglob("*.dcm"))
    leaks, uid_leaks, not_part10, meta_bad = Counter(), 0, 0, 0
    rx = re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)) + r")(?![A-Za-z0-9])", re.I)
    for f in files:
        if f.read_bytes()[128:132] != b"DICM": not_part10 += 1
        ds = pydicom.dcmread(f)
        if ds.file_meta.MediaStorageSOPInstanceUID != ds.SOPInstanceUID or {el.keyword for el in ds.file_meta} - ALLOWED_META: meta_bad += 1
        for el in list(ds.iterall()) + list(ds.file_meta):
            if el.VR in ("SQ", "OB", "OW", "OF", "OD", "UN") or el.keyword in SKIP_FIELDS: continue
            vals = el.value if isinstance(el.value, (list, pydicom.multival.MultiValue)) else [el.value]
            for x in vals:
                if el.VR == "UI": uid_leaks += str(x) in uids
                elif el.VR in ("PN", "LO", "SH", "ST", "LT", "UT", "UC", "CS", "AE"):
                    m = rx.search(str(x))
                    if m: leaks[f"{el.keyword}: {m.group(0)}"] += 1
    check("no source names, IDs, owners, clinics, staff or device IDs left in any tag (nested and file header included)", not leaks, str(dict(leaks.most_common(5))))
    check("no original UIDs left (file header included)", uid_leaks == 0, f"{uid_leaks} values")
    check("file header is new: only class, new SOP UID, transfer syntax, VAIDER-mask's name", meta_bad == 0, f"{meta_bad} files")
    check("every output file is standard DICOM (preamble + DICM)", not_part10 == 0, f"{not_part10} files")
    names_in_paths = [w for w in words if any(w.lower() in str(f.relative_to(out)).lower() for f in out.rglob("*") if "CROSSWALK" not in str(f))]
    check("no source names in DEID_DATA file or folder names", not names_in_paths, str(names_in_paths[:5]))
    offs = [int(r["date_offset_days"]) for r in csv.DictReader(open(out / "CROSSWALK_RESTRICTED" / "crosswalk_patients.csv"))]
    check("every date shift is at least 30 days", offs and min(offs) >= 30, str(offs))
    return files

def ct_tests(tmp):
    print("--- CT / RT mode ---")
    src, out = tmp / "ct_src", tmp / "ct_out"
    make_test_data.make(src); words, uids = source_identifiers(src)
    r = core.run(core.Options(src=str(src), out=str(out)))
    s, v, c = r["summary"], r["verification"], r["counters"]
    check("engine reports ok", r["ok"], str(v))
    check("5 of 8 patients written", (s["patients"], s["patients_kept"]) == (8, 5), f"{s['patients']} / {s['patients_kept']}")
    check("the 3 deliberate failures and the screenshot are excluded, nothing else",
          s["excluded_reasons"] == {"fewer than 41 slice positions": 2, "geometry unverifiable": 1, "structure set frame does not match images": 1,
                                    "screenshot or secondary capture (may show identifiers in the pixels)": 1}, str(s["excluded_reasons"]))
    check("contour named after the animal is flagged", s.get("roi_names_with_identifiers") == 1, str(s.get("roi_names_with_identifiers")))
    check("no write errors", c["errors"] == 0, str(r.get("errors")))
    files = check_output(out, words, uids)
    sets = {}
    for f in files: sets.setdefault(f.parent.parent, Counter())[f.parent.name] += 1
    chain = [m for m in sets.values() if {"RTPLAN", "RTDOSE", "RTIMAGE"} <= set(m)]
    check("RT chain kept together (CT + RTSTRUCT + RTPLAN + RTDOSE + RTIMAGE in one set)",
          len(chain) == 1 and chain[0]["CT"] == 45 and chain[0]["RTSTRUCT"] == 1, str([dict(m) for m in sets.values()]))
    check("raw (no preamble, .v2) export read and written", sum(1 for m in sets.values() if set(m) == {"CT"} and m["CT"] == 45) >= 1)
    r2 = core.run(core.Options(src=str(src), out=str(out)))      # second batch: same IDs must be reused
    xw = (out / "CROSSWALK_RESTRICTED" / "crosswalk_patients.csv").read_text().splitlines()
    check("re-running reuses the same patient IDs", len(xw) - 1 == 5 and r2["ok"], f"{len(xw) - 1} rows")
    try:
        core.run(core.Options(src=str(src), out=str(tmp / "ct_as_xray"), image_type="xray")); check("CT data in X-ray mode writes nothing", False)
    except core.NothingToWrite: check("CT data in X-ray mode writes nothing", True)

def xray_tests(tmp):
    print("--- X-ray mode ---")
    src, out = tmp / "xr_src", tmp / "xr_out"
    make_xray_test_data.make(src); words, uids = source_identifiers(src)
    r = core.run(core.Options(src=str(src), out=str(out), image_type="xray"))
    s, v, c = r["summary"], r["verification"], r["counters"]
    check("engine reports ok", r["ok"], str(v))
    check("3 of 4 animals written, 4 images", (s["patients"], s["patients_kept"], c["files_written"]) == (4, 3, 4),
          f"{s['patients']} / {s['patients_kept']} / {c['files_written']}")
    check("burned-in (3), screenshot (1) and non-radiograph files (2) skipped",
          (s["burned_in_skipped"], s["screenshots_skipped"], s["other_types_skipped"]) == (3, 1, 2),
          str((s["burned_in_skipped"], s["screenshots_skipped"], s["other_types_skipped"])))
    check("images without a burned-in tag are counted for review", s["burned_in_tag_missing"] == 2, str(s["burned_in_tag_missing"]))
    check("no write errors", c["errors"] == 0, str(r.get("errors")))
    files = check_output(out, words, uids)
    gone, kept = Counter(), Counter()
    for f in files:
        ds = pydicom.dcmread(f)
        for k in core.XRAY_REMOVE + ["StationName", "DeviceSerialNumber", "ResponsiblePerson", "PatientAddress", "PatientTelephoneNumbers", "AccessionNumber"]:
            if k in ds: gone[k] += 1
        for k in ("ViewPosition", "BodyPartExamined", "ImagerPixelSpacing", "PatientSpeciesDescription"):
            if k in ds: kept[k] += 1
    check("device, plate, detector, room, owner and accession tags removed", not gone, str(dict(gone)))
    check("view, body part, pixel spacing and species kept", kept["ImagerPixelSpacing"] == 4 and kept["BodyPartExamined"] == 4 and kept["ViewPosition"] == 3, str(dict(kept)))
    check("one folder per study (study_NN)", all(f.parent.parent.name.startswith("study_") for f in files))
    check("deid_xray.csv written", (out / "DEID_DATA" / "deid_xray.csv").is_file())
    try:
        core.run(core.Options(src=str(src), out=str(tmp / "xr_as_ct"))); check("radiographs in CT mode write nothing", False)
    except core.NothingToWrite as e: check("radiographs in CT mode write nothing and point to X-ray mode", "X-ray" in str(e), str(e)[:120])

def us_tests(tmp):
    print("--- Ultrasound mode ---")
    src, out = tmp / "us_src", tmp / "us_out"
    make_us_test_data.make(src); words, uids = source_identifiers(src)
    boxes = json.loads((src / "text_boxes.json").read_text())
    r = core.run(core.Options(src=str(src), out=str(out), image_type="us"))
    s, v, c = r["summary"], r["verification"], r["counters"]
    check("engine reports ok", r["ok"], str(v))
    check("4 animals, 5 images written (JPEG, RLE cine, raw .v2, colour, burned-in marked)", (s["patients_kept"], c["files_written"]) == (4, 5),
          f"{s['patients_kept']} / {c['files_written']}")
    check("report page with no scan area not written; CT and SR skipped", (c["us_scan_area_not_found"], s["other_types_skipped"]) == (1, 2),
          str((c["us_scan_area_not_found"], s["other_types_skipped"])))
    check("all 6 cine frames masked", c["us_frames_masked"] == 10, str(c["us_frames_masked"]))
    check("no write errors", c["errors"] == 0, str(r.get("errors")))
    files = check_output(out, words, uids)
    xf = {row["new_file"]: row["original_relative_path"] for row in csv.DictReader(open(out / "CROSSWALK_RESTRICTED" / "crosswalk_files.csv"))}
    text_left, scan_lost, bad_tags = 0, [], Counter()
    for f in files:
        ds = pydicom.dcmread(f); a = ds.pixel_array
        frames = a if int(ds.get("NumberOfFrames", 1) or 1) > 1 else a[None]
        o = pydicom.dcmread(src / xf[str(f.relative_to(out / "DEID_DATA"))], force=True); core.us_mask.ensure_transfer_syntax(o)
        oa = o.pixel_array; oa = oa if int(o.get("NumberOfFrames", 1) or 1) > 1 else oa[None]
        for x0, y0, x1, y1 in boxes.get(xf[str(f.relative_to(out / "DEID_DATA"))], [[0, 0, a.shape[-1] if a.ndim == 2 else a.shape[-2], a.shape[-2] if a.ndim == 2 else a.shape[-3]]]):
            text_left += int(np.count_nonzero(frames[:, y0:y1, x0:x1]))
        g, og = frames[0] if frames.ndim == 3 else frames[0].mean(axis=2), oa[0] if oa.ndim == 3 else oa[0].mean(axis=2)
        lost = 1 - np.count_nonzero(g[(og > 20) & (np.arange(g.shape[0])[:, None] > 60) & (np.arange(g.shape[1])[None, :] < 520)]) / max(1, np.count_nonzero(og[60:, :520] > 20))
        if lost > 0.03: scan_lost.append(round(float(lost), 3))
        if "IconImageSequence" in ds: bad_tags["IconImageSequence"] += 1
        if str(ds.get("BurnedInAnnotation", "")) != "NO": bad_tags["BurnedInAnnotation"] += 1
        if "SequenceOfUltrasoundRegions" not in ds and "Milo" not in xf[str(f.relative_to(out / "DEID_DATA"))]: bad_tags["regions dropped"] += 1
    check("burned-in name, ID, date, clinic and settings text blacked out on every frame", text_left == 0, f"{text_left} pixels")
    check("ultrasound picture kept (under 3% of scan pixels lost)", not scan_lost, str(scan_lost))
    check("thumbnail removed, BurnedInAnnotation=NO, Ultrasound Regions kept", not bad_tags, str(dict(bad_tags)))
    check("one PNG preview per written image", len(list((out / "US_QC_PREVIEWS").rglob("*.png"))) == 5)
    check("deid_us.csv written", (out / "DEID_DATA" / "deid_us.csv").is_file())
    try:
        core.run(core.Options(src=str(src), out=str(tmp / "us_as_ct"))); check("ultrasound in CT mode writes nothing", False)
    except core.NothingToWrite as e: check("ultrasound in CT mode writes nothing and points to Ultrasound mode", "Ultrasound" in str(e), str(e)[:120])

def main():
    keep = "--keep" in sys.argv
    tmp = Path(tempfile.mkdtemp(prefix="vaider_selftest_"))
    try:
        ct_tests(tmp); xray_tests(tmp); us_tests(tmp)
    finally:
        if keep: print("kept:", tmp)
        else: shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} checks passed")
    sys.exit(0 if all(results) else 1)

if __name__ == "__main__": main()
