# Payload SDK startup patch

`lapy.elf` carries the startup code (`crt1.o`) of the
[ps5-payload-dev SDK](https://github.com/ps5-payload-dev/sdk). That code exits
before `main` on a firmware it has no kernel offsets for: SDK v0.42 stops at
13.60, so on 14.00 and later the helper never elevated CD Player and opening
`/dev/cdN` failed with "Permission denied".

`tools/build-lapy-helper.py` therefore uses the v0.50 release with `crt1.o`
rebuilt from the pinned SDK commit `dfcd88c` (firmware up to 14.42).

`crt-iommu-on-demand.patch` is taken unchanged from
[PS5SX2](https://github.com/Swordpdf/PS5SX2) (`ps5/payload-sdk/`, Copyright (C)
2026 swordpdf, GPL-3.0-or-later). SDK v0.43 and later search kernel memory for
IOMMU data at every start and exit when it is not found; the helper does not
need it, so the patch defers the search to first use.

To support a newer firmware, move `SDK_COMMIT` and `NEWEST_FIRMWARE` in
`tools/build-lapy-helper.py` to an SDK commit that lists it in `crt/kernel.c`.
