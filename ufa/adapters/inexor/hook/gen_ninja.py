#!/usr/bin/env python3
"""Write build.ninja for the Inexor client and server without Conan, gluegen, gRPC or CEF."""
import glob, os, sys
root = sys.argv[1]            # build tree holding inexor/
out = sys.argv[2]             # object directory
src = lambda *g: [p for x in g for p in sorted(glob.glob(f"{root}/inexor/{x}", recursive=True))]

engine = "blend client command console decal depthfx dynlight explosion frame glemu grass main material movie normal octa octaedit octarender pvs renderbackground rendergl renderparticles rendersky rendertext rendertarget renderva shader water world worldio serverbrowser shadowmap lightmap glare blob".split()
fps = "ai client entities fps movable render scoreboard waypoint weapon".split()
client_files = (src("shared/*.cpp", "client/**/*.cpp")
                + [f"{root}/inexor/engine/{e}.cpp" for e in engine]
                + [f"{root}/inexor/fpsgame/{e}.cpp" for e in fps]
                + src("hookc/*.cpp"))
server_files = (src("shared/*.cpp", "server/**/*.cpp")
                + [f"{root}/inexor/fpsgame/{e}.cpp" for e in ("server", "entities")]
                + [f"{root}/inexor/engine/{e}.cpp" for e in ("command", "worldio")]
                + src("hooks/*.cpp"))
io = [f for f in src("io/**/*.cpp") if "/input/" not in f]
common_mods = src("util/*.cpp", "network/legacy/*.cpp", "crashreporter/*.cpp", "gamemode/*.cpp") + io
client_mods = [f for f in src("io/input/*.cpp") if "SDL2Keyboard" not in f] + src("texture/**/*.cpp", "model/**/*.cpp", "physics/**/*.cpp", "sound/**/*.cpp", "ui/legacy/*.cpp", "ui/screen/*.cpp")

w = open(f"{out}/build.ninja", "w")
incs = f"-I{root} -I{out}/../spdlog/include -I/usr/include/SDL2"
base = ("-fomit-frame-pointer -fno-strict-aliasing -fsigned-char -pipe -w -g1 -O2 -fno-threadsafe-statics "
        "-std=gnu++14 -fpermissive -m64 -march=x86-64 -D__STDC_CONSTANT_MACROS -D__STDC_FORMAT_MACROS "
        "-D_USE_MATH_DEFINES -DHAVE_M_PI -D_FILE_OFFSET_BITS=64 -DNDEBUG -DBOOST_BIND_GLOBAL_PLACEHOLDERS "
        "-DSPDLOG_NO_THREAD_ID -DBOOST_ALLOW_DEPRECATED_HEADERS "
        + incs)
w.write(f"""cxxflags = {base}
rule cxx
  command = g++ $cxxflags $defs -c $in -o $out -MMD -MF $out.d
  depfile = $out.d
  deps = gcc
  description = CXX $out
rule link
  command = g++ $in -o $out $libs
  description = LINK $out
""")
def obj(f, tag):
    rel = os.path.relpath(f, root).replace("/", "_")
    return f"{tag}/{rel}.o"
def emit(files, tag, defs):
    objs = []
    for f in files:
        o = obj(f, tag)
        w.write(f"build {o}: cxx {f}\n  defs = {defs}\n")
        objs.append(o)
    return objs
m = emit(common_mods, "m", "")
cm = emit(client_mods, "cm", "")
c = emit(client_files, "c", "-DCLIENT")
s = emit(server_files, "s", "-DSERVER -DSTANDALONE")
w.write(f"build inexor-core-client: link {' '.join(c + cm + m)}\n  libs = -lSDL2 -lSDL2_image -lenet -lGL -lz -lboost_filesystem -lpthread -ldl\n")
w.write(f"build inexor-core-server: link {' '.join(s + m)}\n  libs = -lenet -lz -lboost_filesystem -lpthread -ldl\n")
w.close()
print(len(c + cm + m), len(s + m))
