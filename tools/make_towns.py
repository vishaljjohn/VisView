#!/usr/bin/env python3
"""Build web/vendor/towns.tsv.gz, the offline town list used to name places (Windows/Linux, and the Mac when offline),
from the GeoNames dump (CC BY 4.0, https://www.geonames.org). Download these three files into one folder first:

  https://download.geonames.org/export/dump/cities500.zip   (unzip it: cities500.txt, every place with 500+ people)
  https://download.geonames.org/export/dump/admin1CodesASCII.txt
  https://download.geonames.org/export/dump/countryInfo.txt

  python3 tools/make_towns.py FOLDER

The file: lines starting "A\t" map "CC.code" to a state/region name, "C\t" map a country code to its name; every other
line is  name, lat, lon, CC, region code, population  (tab-separated; lat/lon to 4 places, about 10 m)."""
import gzip
import os
import sys

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP = {"PPLX", "PPLH", "PPLQ", "PPLW", "PPLCH"}   # parts of a city, historical, abandoned, destroyed


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    src = sys.argv[1]
    out = os.path.join(APP, "web", "vendor", "towns.tsv.gz")
    lines = []
    for ln in open(os.path.join(src, "countryInfo.txt"), encoding="utf-8"):
        if ln.startswith("#") or not ln.strip():
            continue
        f = ln.rstrip("\n").split("\t")
        lines.append("C\t%s\t%s" % (f[0], f[4]))
    for ln in open(os.path.join(src, "admin1CodesASCII.txt"), encoding="utf-8"):
        f = ln.rstrip("\n").split("\t")
        if len(f) >= 2:
            lines.append("A\t%s\t%s" % (f[0], f[1]))
    n = 0
    for ln in open(os.path.join(src, "cities500.txt"), encoding="utf-8"):
        f = ln.rstrip("\n").split("\t")
        if f[6] != "P" or f[7] in SKIP:
            continue
        lines.append("%s\t%.4f\t%.4f\t%s\t%s\t%s" % (f[1], float(f[4]), float(f[5]), f[8], f[10], f[14] or "0"))
        n += 1
    with gzip.open(out, "wt", encoding="utf-8", compresslevel=9) as fh:
        fh.write("\n".join(lines) + "\n")
    print("%d towns -> %s (%.1f MB)" % (n, out, os.path.getsize(out) / 1e6))


if __name__ == "__main__":
    main()
