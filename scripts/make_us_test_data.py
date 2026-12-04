"""Synthetic veterinary ultrasound images (DICOM) for testing VAIDER-mask in ultrasound mode. All names are invented.
Usage: python make_us_test_data.py <outdir>

Every image has text burned into the pixels (the dog's name, owner, ID, date, clinic) above and beside the scan, like a real scanner.
Where that text is drawn is saved in <outdir>/text_boxes.json, so a test can check that it was blacked out.

  Clinic_A/Luna   abdomen, 2 grey sector images with the Ultrasound Regions tag; one is JPEG compressed and colour (YBR), like most
                  exports. Owner, clinic, vet in free text, a private tag, a thumbnail (Icon Image Sequence) with the text in it.
  Clinic_A/Milo   a 6-frame cine loop of a linear probe, RLE compressed, no Ultrasound Regions tag: found from the speckle.
  Clinic_A/Kira   one sector image (raw file: no preamble, no DICM, '.v2' name) plus a measurement report page (secondary
                  capture, text only). The report has no scan area and must NOT be written.
  Clinic_B/Zeus   cardiac sector image marked BurnedInAnnotation=YES (masked and written in ultrasound mode).
  Clinic_B/other  a CT slice and a structured report (SR) carrying the patient name: both skipped in ultrasound mode.
A run with default settings writes 5 images for 4 animals; 1 report page is not written (scan area not found) and 2 other files are skipped."""
import json, sys, numpy as np, pydicom
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageDraw
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.encaps import encapsulate
from pydicom.uid import generate_uid, ExplicitVRLittleEndian, RLELossless

US, US_MF, SC = "1.2.840.10008.5.1.4.1.1.6.1", "1.2.840.10008.5.1.4.1.1.3.1", "1.2.840.10008.5.1.4.1.1.7"
JPEG_BASELINE = "1.2.840.10008.1.2.4.50"
H, W = 480, 640
BOXES = {}

def sector(rng, kind="sector"):
    """Speckle image of a sector (or linear) scan on black. Returns (gray image, scan mask)."""
    yy, xx = np.mgrid[0:H, 0:W].astype(float)
    if kind == "linear":
        m = (yy >= 70) & (yy < 440) & (xx >= 140) & (xx < 500)
    else:
        cx, cy = 320, 40; r = np.hypot(xx - cx, yy - cy); a = np.degrees(np.arctan2(xx - cx, yy - cy))
        m = (r > 30) & (r < 420) & (np.abs(a) < 38) & (yy < 455)
    speck = rng.rayleigh(1.0, (H, W)); speck = np.clip(speck / speck.max() * 255 * 1.6, 0, 255)
    tissue = 70 + 60 * np.sin(yy / 40.0) ** 2
    bladder = np.hypot(xx - 330, yy - 260) < 45                          # anechoic (black) structure inside the scan
    img = np.where(m, np.clip(tissue * speck / 128, 0, 255), 0); img[m & bladder] = 4
    return img.astype(np.uint8), m

def burn(img, tag, lines_top, lines_side):
    """Draw scanner-style text above and to the right of the scan; record each text box."""
    pil = Image.fromarray(img); d = ImageDraw.Draw(pil); boxes = []
    for i, t in enumerate(lines_top):
        x, y = 12 + 330 * (i % 2), 6 + 14 * (i // 2); d.text((x, y), t, fill=255); boxes.append(d.textbbox((x, y), t))
    for i, t in enumerate(lines_side):
        x, y = 540, 90 + 16 * i; d.text((x, y), t, fill=230); boxes.append(d.textbbox((x, y), t))
    BOXES[tag] = [list(map(int, b)) for b in boxes]
    return np.array(pil)

def base(path, cls, name, pid, owner, clinic, study, extra=None):
    sop = generate_uid(); m = FileMetaDataset(); m.TransferSyntaxUID = ExplicitVRLittleEndian; m.MediaStorageSOPClassUID = cls; m.MediaStorageSOPInstanceUID = sop
    ds = FileDataset(str(path), {}, file_meta=m, preamble=b"\0" * 128); ds.is_little_endian, ds.is_implicit_VR = True, False
    ds.SOPClassUID, ds.SOPInstanceUID, ds.Modality = cls, sop, "US"
    ds.PatientName, ds.PatientID, ds.ResponsiblePerson, ds.PatientBirthDate = name, pid, owner, "20190310"
    ds.PatientSpeciesDescription, ds.PatientBreedDescription, ds.PatientSex, ds.PatientAge = "Canine", "Labrador Retriever", "M", "005Y"
    ds.PatientTelephoneNumbers = "+1 607 555 0199"; ds.PatientAddress = "12 Elm St, Ithaca NY"
    ds.InstitutionName, ds.InstitutionAddress, ds.StationName = clinic, "930 Campus Rd", "US-ROOM1"
    ds.StudyInstanceUID, ds.SeriesInstanceUID = study, generate_uid(); ds.StudyDate = ds.SeriesDate = ds.AcquisitionDate = "20240918"
    ds.StudyTime = "141200"; ds.AccessionNumber = "ACC" + pid; ds.StudyID = "8812"
    ds.ReferringPhysicianName = "Hart^Olivia"; ds.OperatorsName = "Kim^Daniel"
    ds.StudyDescription = f"Abdomen {name.split('^')[0]} - ref Dr Hart"; ds.BodyPartExamined = "ABDOMEN"
    ds.Manufacturer, ds.ManufacturerModelName, ds.DeviceSerialNumber = "SynthSound", "Vet 9", "SN-55120"
    ds.TransducerData = ["C5-2", "", ""]
    ds.add_new(0x00291010, "LO", "USVENDOR"); ds.add_new(0x00291011, "LO", f"{name} {owner}")
    for k, v in (extra or {}).items(): setattr(ds, k, v)
    return ds

def regions(ds, x0=0, y0=40, x1=639, y1=459):
    r = Dataset(); r.RegionSpatialFormat = 1; r.RegionDataType = 1; r.RegionFlags = 0
    r.RegionLocationMinX0, r.RegionLocationMinY0, r.RegionLocationMaxX1, r.RegionLocationMaxY1 = x0, y0, x1, y1
    r.PhysicalUnitsXDirection = r.PhysicalUnitsYDirection = 3; r.PhysicalDeltaX = r.PhysicalDeltaY = 0.02
    ds.SequenceOfUltrasoundRegions = [r]

def pixels(ds, img, rgb=False):
    if rgb: img = np.stack([img, img, (img * 0.9).astype(np.uint8)], axis=2)
    ds.Rows, ds.Columns = img.shape[:2]; ds.BitsAllocated = ds.BitsStored = 8; ds.HighBit = 7; ds.PixelRepresentation = 0
    ds.SamplesPerPixel = 3 if rgb else 1; ds.PhotometricInterpretation = "RGB" if rgb else "MONOCHROME2"
    if rgb: ds.PlanarConfiguration = 0
    ds.PixelData = img.tobytes()

def jpeg(ds, img):
    """JPEG baseline, colour stored as YBR_FULL_422: what most ultrasound machines send."""
    rgb = np.stack([img, img, (img * 0.9).astype(np.uint8)], axis=2); b = BytesIO()
    Image.fromarray(rgb).save(b, format="JPEG", quality=92, subsampling=1)
    ds.Rows, ds.Columns = img.shape; ds.BitsAllocated = ds.BitsStored = 8; ds.HighBit = 7; ds.PixelRepresentation = 0
    ds.SamplesPerPixel = 3; ds.PhotometricInterpretation = "YBR_FULL_422"; ds.PlanarConfiguration = 0
    ds.PixelData = encapsulate([b.getvalue()]); ds["PixelData"].VR = "OB"; ds.file_meta.TransferSyntaxUID = JPEG_BASELINE
    ds.LossyImageCompression = "01"

def icon(ds, img):
    it = Dataset(); small = img[::8, ::8]
    it.Rows, it.Columns = small.shape; it.SamplesPerPixel = 1; it.PhotometricInterpretation = "MONOCHROME2"
    it.BitsAllocated = it.BitsStored = 8; it.HighBit = 7; it.PixelRepresentation = 0; it.PixelData = small.tobytes()
    ds.IconImageSequence = [it]

def save(ds, path, raw=False):
    path.parent.mkdir(parents=True, exist_ok=True); ds.save_as(path, enforce_file_format=True)
    if raw:
        r = pydicom.dcmread(path); r.preamble = None; del r.file_meta
        pydicom.dcmwrite(path, r, enforce_file_format=False, implicit_vr=True, little_endian=True)

def text(name, pid, clinic, extra=""):
    return ([f"{name.split('^')[0].upper()} {name.split('^')[1].upper()}", clinic.upper(), f"ID {pid}", "18/09/2024 14:12", extra or "ABD SURVEY"],
            ["C5-2", "8.0MHz", "G 62", "D 14cm", "FR 31", "MI 0.9"])

def make(root):
    root = Path(root); rng = np.random.default_rng(7); BOXES.clear()
    st = generate_uid(); a = ("Luna^Parker", "UV3001", "Parker^Emma", "Finger Lakes Animal Hospital", st)
    img, _ = sector(rng); img = burn(img, "Clinic_A/Luna/img1.dcm", *text(a[0], a[1], a[3]))
    ds = base(root / "Clinic_A/Luna/img1.dcm", US, *a); regions(ds); pixels(ds, img); icon(ds, img); save(ds, root / "Clinic_A/Luna/img1.dcm")
    img, _ = sector(rng); img = burn(img, "Clinic_A/Luna/img2.dcm", *text(a[0], a[1], a[3], "LIVER"))
    ds = base(root / "Clinic_A/Luna/img2.dcm", US, *a); regions(ds); jpeg(ds, img); save(ds, root / "Clinic_A/Luna/img2.dcm")

    st = generate_uid(); b = ("Milo^Reyes", "UV3002", "Reyes^Carlos", "Finger Lakes Animal Hospital", st)
    frames = []
    for f in range(6):
        img, _ = sector(rng, "linear"); img = np.roll(img, f * 2, axis=0) * (np.arange(H)[:, None] >= 70); frames.append(img.astype(np.uint8))
    tl, sl = text(b[0], b[1], b[3], "BLADDER")
    burned = [burn(fr, "Clinic_A/Milo/cine.dcm", tl, sl) for fr in frames]
    ds = base(root / "Clinic_A/Milo/cine.dcm", US_MF, *b); ds.NumberOfFrames = 6; ds.FrameTime = 33.3; ds.FrameIncrementPointer = 0x00181063
    pixels(ds, np.stack(burned)); ds.Rows, ds.Columns = H, W
    ds.compress(RLELossless, np.stack(burned)); save(ds, root / "Clinic_A/Milo/cine.dcm")

    st = generate_uid(); c = ("Kira^Novak", "UV3003", "Novak^Petra", "Finger Lakes Animal Hospital", st)
    img, _ = sector(rng); img = burn(img, "Clinic_A/Kira/img_001.v2", *text(c[0], c[1], c[3], "SPLEEN"))
    ds = base(root / "Clinic_A/Kira/img_001.v2", US, *c); regions(ds); pixels(ds, img); save(ds, root / "Clinic_A/Kira/img_001.v2", raw=True)
    page = Image.new("L", (W, H), 0); d = ImageDraw.Draw(page)
    for i, t in enumerate(["MEASUREMENT REPORT", f"Patient: {c[0]}", f"Owner: {c[2]}", f"ID: {c[1]}", "Spleen L 6.2 cm", "Spleen W 1.9 cm", "Liver span 9.1 cm"]):
        d.text((40, 40 + 22 * i), t, fill=255)
    ds = base(root / "Clinic_A/Kira/report.dcm", SC, *c, extra={"ImageType": ["DERIVED", "SECONDARY"]}); pixels(ds, np.array(page)); save(ds, root / "Clinic_A/Kira/report.dcm")

    st = generate_uid(); e = ("Zeus^Okafor", "UV4001", "Okafor^Ada", "Southern Tier Cardiology", st)
    img, _ = sector(rng); img = burn(img, "Clinic_B/Zeus/echo.dcm", *text(e[0], e[1], e[3], "ECHO RPLA"))
    ds = base(root / "Clinic_B/Zeus/echo.dcm", US, *e, extra={"BurnedInAnnotation": "YES", "BodyPartExamined": "HEART"}); regions(ds); pixels(ds, img, rgb=True)
    save(ds, root / "Clinic_B/Zeus/echo.dcm")

    ct = base(root / "Clinic_B/other/ct.dcm", "1.2.840.10008.5.1.4.1.1.2", "Rex^Lund", "UV4002", "Lund^Erik", "Southern Tier Cardiology", generate_uid())
    ct.Modality = "CT"; pixels(ct, np.zeros((16, 16), np.uint8)); save(ct, root / "Clinic_B/other/ct.dcm")
    sr = base(root / "Clinic_B/other/report_sr.dcm", "1.2.840.10008.5.1.4.1.1.88.33", *e); sr.Modality = "SR"; save(sr, root / "Clinic_B/other/report_sr.dcm")
    (root / "Clinic_B/readme.txt").write_text("not dicom")
    (root / "text_boxes.json").write_text(json.dumps(BOXES, indent=1))

if __name__ == "__main__": make(sys.argv[1])
