# VAIDER-mask for ultrasound

VAIDER-mask has three modes: **CT / MR / radiotherapy**, **X-ray** (see [README_XRAY.md](README_XRAY.md)) and **Ultrasound**. This page explains Ultrasound mode.

In short: Ultrasound mode takes a folder of DICOM ultrasound images and cine loops. Ultrasound screens nearly always show the animal's name, ID, date, clinic and machine settings **in the image itself**, so this mode does two things. It blacks out everything outside the ultrasound picture, on every frame. It also removes or replaces the identifying metadata, the same way as the other modes. The original files are never changed.

The pixel masking is adapted from MEDE (Rempe et al., *De-identification of medical imaging data: a comprehensive tool for ensuring patient privacy*, European Radiology 2025), via the VAIDER Lab script `ultrasound_deidentify.py`.

## How to use it

1. Start VAIDER-mask (`START_Mac.command` or `START_Windows.bat`). The first start after updating installs the image decoders ultrasound needs (Pillow, pylibjpeg). This needs internet once.
2. In **section 0**, choose **Ultrasound**. The page shows only the settings that apply.
3. Choose the source folder (searched through all subfolders), an output folder, and ideally a separate restricted folder for the crosswalk.
4. Click **Scan only (dry run)**. Nothing is written. Check the counts: images, cine loops, how many have the Ultrasound Regions tag, how many are secondary captures.
5. Click **De-identify**.
6. **Look through `US_QC_PREVIEWS` before sharing anything.** Automatic masking is best effort, not a guarantee.

## How the burned-in text is removed

For each image, VAIDER-mask finds the ultrasound picture and paints every other pixel black (value 0), on every frame of a cine loop:

1. **Ultrasound Regions tag** (`SequenceOfUltrasoundRegions`, 0018,6011). Most scanners record where the scan is. VAIDER-mask uses that rectangle.
2. **Speckle.** Ultrasound has fine grainy texture everywhere inside the picture, while text sits on a flat background. VAIDER-mask finds the largest textured area and keeps its convex outline. This is used when the tag is missing. When the tag is there, it trims the rectangle to the real sector shape.
3. For cine loops, the outline is found from the brightest value over up to 15 frames, because the text stays still and the picture moves.
4. **If no picture is found, the image is not written.** This is what happens to measurement pages, report pages and worksheets. It is counted on the page and in `deid_us.csv`.

There are two masking choices in section 6:

| Choice | Blacks out | Keeps |
|---|---|---|
| **Everything outside the ultrasound picture** (default, safest) | Name, ID, date, clinic, operator, settings, depth ruler, logos, colour bars | The picture only. `BurnedInAnnotation` is set to `NO`. |
| **Only the band above the picture** | The strip above the scan, where most machines put the patient details | Settings and the depth ruler at the sides. Anything identifying written elsewhere stays, so `BurnedInAnnotation` is not changed. |

**Edge margin** (pixels): 0 keeps the exact edge. A negative value trims the kept area slightly, which removes text drawn on the very edge of the scan. A positive value widens it.

Masked images are saved **uncompressed**: lossless, and readable by any DICOM viewer. JPEG-compressed source images are decoded first, so `LossyImageCompression` stays `01` where the source had it. Colour (YBR) images are saved as RGB. Palette-colour images are converted to RGB.

## What it reads, and what it skips

| Read, masked and de-identified | Skipped (not written) |
|---|---|
| DICOM modality **US** (and IVUS): single images and multi-frame cine loops | CT, MR, X-ray, radiotherapy files, structured reports (SR), presentation states, any other DICOM type |
| Uncompressed, JPEG, JPEG Lossless, JPEG 2000 and RLE images | Images where no ultrasound picture is found (report and measurement pages) |
| Secondary capture images with modality US (many scanners save ordinary images this way) | Non-DICOM files such as PNG, JPEG or TIFF |
| Files with or without the usual DICOM header, any file name | |
| Images marked `BurnedInAnnotation = YES` (they are masked like the rest) | |

All images from one visit (one DICOM study) stay together in one folder.

## What happens to the metadata

The same as X-ray mode ([README_XRAY.md](README_XRAY.md#what-happens-to-the-metadata)): names, IDs, vets, clinic and UIDs replaced; owner, staff, station, birth date, other IDs and private tags removed; dates shifted per animal; names and IDs redacted from free text; a new file header. In addition:

- **Removed** in all modes: `IconImageSequence`, a thumbnail of the original image that would still show the burned-in text.
- **Removed** with the station group: PerformedStationName, PerformedStationAETitle, PerformedLocation, ScheduledStationName, ScheduledStationAETitle, ScheduledProcedureStepLocation, RequestingService.
- **Kept**: the Ultrasound Regions tag (needed for measurements: pixel size, region type), transducer data, frame time, body part, species, breed, sex, age.

## What it does NOT do

- **Text inside the picture is not removed.** Labels typed by the sonographer on the image ("L KIDNEY", or the animal's name), measurement callipers and body markers stay. Look through the previews.
- **No interactive box drawing yet.** Your standalone script could keep some on-screen text (probe, depth) and black out only boxes you drew per screen layout. That is not in VAIDER-mask; use the "band above the picture" choice, or the standalone script, if you need it.
- **No OCR.**
- It does not read PNG, JPEG or TIFF images. Only DICOM.
- An animal whose every image is a report page still gets a new ID in the crosswalk (the pixels are only read while writing), but no files are written for it.
- Tested on synthetic images only so far.

## What you get

```
DEID_DATA/                      share this, after review
  Z001001/study_01/US/US_0000.dcm, US_0001.dcm …    one folder per animal and per study
  deid_us.csv                   one row per study (see below)
  deid_index.csv                one row per file
  run_report.json               settings, counts and the checks below
US_QC_PREVIEWS/                 a PNG of the first frame of every written image, same folder layout. Look through these.
CROSSWALK_RESTRICTED/           NEVER share: links new IDs back to the real animals
```

`deid_us.csv` columns: new patient ID, study number, modalities, images written, frames, body parts, species, breed, sex, neutered, age, masking choice, how each image's scan area was found (`dicom_regions`, `dicom_regions+speckle` or `speckle`), images not written because no scan area was found, images marked burned-in in the source, QC pass, notes.

## Checks after writing

Everything the other modes check (no known name or ID left in any tag, removed fields gone, file header UID, references), plus:

- every written file is read back from disk, and **every pixel outside the kept area must be 0 on every frame**;
- the pixel data on disk must be exactly the masked image.

## Testing it

- `python3 scripts/selftest.py` tests all three modes on invented data and should end with `48/48 checks passed`. The ultrasound part checks, pixel by pixel, that the burned-in text is gone on every frame and that the picture is kept.
- `python3 scripts/make_us_test_data.py <folder>` creates invented ultrasound data to try the page with: 4 dogs, including a JPEG colour image, an RLE cine loop with no Ultrasound Regions tag, a raw `.v2` file and a report page that must not be written, plus a CT slice and an SR that must be skipped. A default run writes 5 images for 4 animals.
