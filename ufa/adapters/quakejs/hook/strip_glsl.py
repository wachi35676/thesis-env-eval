#!/usr/bin/env python3
"""Write copies of the paks without glsl/ for the screenshot client only.

OpenArena 0.8.8 ships old shader files under glsl/. The QuakeJS renderer loads a file of the same
name in preference to its built in shaders, and those files do not compile with it. The server
never reads them. Usage: strip_glsl.py <paks dir> <out dir>
"""
import os
import sys
import zipfile

src, out = sys.argv[1], sys.argv[2]
os.makedirs(out, exist_ok=True)
for name in sorted(os.listdir(src)):
    if not name.endswith(".pk3"):
        continue
    with zipfile.ZipFile(os.path.join(src, name)) as z:
        drop = [i for i in z.infolist() if i.filename.lower().startswith("glsl/")]
        if not drop:
            continue
        with zipfile.ZipFile(os.path.join(out, name), "w", zipfile.ZIP_STORED) as w:
            for i in z.infolist():
                if not i.filename.lower().startswith("glsl/") and not i.is_dir():
                    w.writestr(i, z.read(i.filename), compress_type=zipfile.ZIP_DEFLATED)
    print(name, "dropped", len(drop))
