# Review small attachments and surface details

A missing wire or a blurred label may occupy only a few dozen pixels. Run the [production color check](production.md#independent-material-checks-on-production-scenes) with `--images review`. Choose the folder for one job by its zero-based position in the job array. For the first job, run the following from the checkout root with Python 3.11+, NumPy and Pillow.

```sh
python scripts/local_detail.py review/0 details.json --json
python scripts/test_local_detail.py
```

Open the flagged PNG at native resolution. Each row gives `xywh` in the 512 × 512 source panel, measured from the top left. Add 512 to x for the decoded module and 1024 for the amplified difference. Compare the same spot in nearby views before attributing a defect to a mesh or texture. Keep the source, module, production report and PNGs together. The scan records the SHA-256 of each triptych.

The optional report file contains the result alone. With `--json` or no report path, stdout includes `exit` and either `result` or `error`. Python callers can use `local_detail.analyze_views(folder)`. A completed scan returns 0 by default. Check `review_needed` or use `--fail-on-warning` for exit 1 when regions are flagged. Missing, malformed or inconsistent images and occupied report paths return 2. Check the original production report for errors, flags and gate results even when the scan finds no regions.

## How to read the warnings

Each view lists up to three distinct 16 × 16 windows per category, scanned every eight pixels. Counts in `affected_pixels` include all pixels meeting the per-pixel threshold, even if they are too scattered to flag a window. Window errors and contrast are averages on a 0–1 scale. The table uses 8-bit RGB levels.

| Warning | Trigger in one window |
| --- | --- |
| `missing` or `added` | At least 12 pixels with a channel ≥16 facing a fully black 3 × 3 neighborhood in the other panel. Inspect holes and attachments. |
| `surface_color` | At least 24 interior pixels with residual ≥32 and a window mean ≥16. Residual measures the source color outside the module’s local 3 × 3 channel ranges. Inspect plates and texture seams. |
| `lost_detail` | At least 24 pixels with contrast loss ≥24 and a window mean ≥12. Compare the source’s 3 × 3 contrast against the strongest module contrast within one pixel. Inspect lettering and engravings. |

The five opaque 8-bit RGB triptychs must be named `1.png` through `5.png`. The scanner checks the 1536 × 512 dimensions, rejects files over 4 MiB and requires at least one nonblack pixel in each comparison panel. The renderer computes the 4× difference before rounding the panels independently, so the scanner allows up to four levels of rounding error per channel.

Pixels alone cannot verify camera or model identity. A black surface can resemble a hole. Texture downsampling can legitimately reduce contrast. Subpixel changes and nearby competing edges can escape detection. Use this review alongside geometry checks and actual Studio captures. It measures base color only.
