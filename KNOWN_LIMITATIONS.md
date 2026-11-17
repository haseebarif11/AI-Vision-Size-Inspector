# Known limitations

- The supplied `Sizing app.pdf` has 13 physical pages (page 13 is blank) and 14 numbered sections; all numbered sections are mapped in the coverage report. The project retains the requested SQLite replacement; direct ERPNext integration is outside this Day 3 scope.
- Frigate support is optional and implemented without a live Frigate server test. Docker Compose validation, authentication against an installation, camera discovery, snapshots and go2rtc restream need an operator's Frigate instance.
- No physical camera or reference samples were available. Calibration accuracy, physical garment landmarks and the accuracy page's sample count remain unverified; current physical accuracy sample count is zero.
- Direct private-network RTSP/HTTP single-frame input and 2-second periodic snapshot preview are implemented. Public camera hosts are refused. Real camera URLs, codecs, and network failures remain hardware/environment-dependent and were only tested with mocks.
- Garment landmarks are contour-based or manual. There is no pretrained keypoint model; some anatomical points cannot be reliably inferred from an arbitrary flat silhouette.
- Reference comparison is limited to segmented 2D raster silhouettes. Registration is limited, and shape thresholds provide visual review alerts rather than a universal defect score or calibrated dimensions.
- Category-aware specification presets are available, but a complete industry standard library is not.
- True 3D measurements and depth/stereo processing are unsupported. A formula-only cuboid volume calculator uses three independently entered dimensions and is not a vision measurement.
- Analytics describe records and groupings. Supplier metrics require supplier metadata; correlations do not establish causes or individual responsibility. Process capability statistics are not reported.
- A single synthetic CPU timing benchmark was run. It does not establish camera latency, physical accuracy or production capacity. No responsive browser screenshot or cross-browser verification was performed; AppTest is headless.
- ZIP excludes `.venv`, `.git`, caches and generated logs. Install dependencies using the documented command before running.
