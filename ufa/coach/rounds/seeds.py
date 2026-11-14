"""The seed block scheme of ROUNDS-REGISTRATION.md section 5, and the seed verification of 5.3.

    group        = 300000 + 1000 G + 100 R + j      (confirmation, j = 0..5)
    development  = 300000 + 1000 G + 900 + d        (d = 0..99)
    episode seed = 10 group + k                     (k = 0, 1, 2)
    launch seed  = 10 * first group + 9             (one launch per body)
                 = episode seed + 5                 (the four games with one launch per episode)

The verification reads files only. It never opens a file of a game process and never starts one.
"""
from __future__ import annotations

import gzip
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Iterable, Iterator

from .games import GAMES, ONE_LAUNCH_PER_EPISODE

BASE = 300000
N_GROUPS = 6
EPISODES = 3
#: Section 5.2. Every seed the project has used lies at or below this (groups up to 23,899 give
#: episode seeds up to 238,999, launch seeds are groups or 10 times a group plus 0 to 9).
USED_SEED_CEILING = 239_999


def groups(G: int, rnd: int) -> list[int]:
    if not (1 <= G <= 65 and 0 <= rnd <= 7):
        raise ValueError(f"no block for G={G} R={rnd}")
    return [BASE + 1000 * G + 100 * rnd + j for j in range(N_GROUPS)]


def dev_groups(G: int) -> list[int]:
    return [BASE + 1000 * G + 900 + d for d in range(100)]


def episode_seed(group: int, k: int) -> int:
    return 10 * group + k


def launch_seed_body(first_group: int) -> int:
    return 10 * first_group + 9


def launch_seed_episode(ep_seed: int) -> int:
    return ep_seed + 5


def game_seeds(slug: str, rnd: int) -> dict[str, Any]:
    """Every planned number of one game in one round."""
    g = GAMES[slug]
    gs = groups(g.G, rnd)
    eps = [episode_seed(x, k) for x in gs for k in range(EPISODES)]
    per_ep = slug in ONE_LAUNCH_PER_EPISODE
    launches = [launch_seed_episode(e) for e in eps] if per_ep else [launch_seed_body(gs[0])]
    return {"G": g.G, "groups": gs, "episode_seeds": eps, "launch_seeds": launches,
            "launch_mode": "one launch per episode" if per_ep else "one launch per body"}


def planned_numbers(slugs: Iterable[str], rnd: int) -> dict[int, list[str]]:
    """number -> what it is, for every planned number of the round."""
    out: dict[int, list[str]] = {}
    for s in slugs:
        gs = game_seeds(s, rnd)
        for kind in ("groups", "episode_seeds", "launch_seeds"):
            for n in gs[kind]:
                out.setdefault(n, []).append(f"{s} {kind[:-1].replace('_', ' ')}")
    return out


# ====================================================================== adapter seed handling
_REDUCE = re.compile(r"seed[^\n]{0,80}?(?:&\s*(0x[0-9a-fA-F]+|\d+)|%\s*\(?\s*(\d[\d_]*|2\s*\*\*\s*\d+))")
_SRC_EXT = (".py", ".js", ".mjs", ".ts", ".gd", ".cs", ".c", ".cpp", ".h", ".qc", ".java", ".lua", ".sh")


def adapter_reductions(slug: str, adapters: Path) -> list[dict[str, Any]]:
    """Seed reductions written in the adapter's own sources (adapter.py and hook/), read as text.
    The bugs folder of the adapter is not read. Each hit names the file, the line and the
    operation, and says whether it can change a planned seed (a mask below 2**31 or a modulus)."""
    d = adapters / slug
    out = []
    for root, dirs, files in os.walk(d):
        dirs[:] = [x for x in dirs if x not in ("bugs", "__pycache__", "node_modules", ".git")]
        for f in files:
            if not f.endswith(_SRC_EXT):
                continue
            p = Path(root) / f
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for i, line in enumerate(text.splitlines(), 1):
                for m in _REDUCE.finditer(line):
                    if m.group(1):
                        v = int(m.group(1), 0)
                        op, effective = f"& {m.group(1)}", v < 0x7FFFFFFF
                    else:
                        raw = m.group(2).replace("_", "").replace(" ", "")
                        v = 2 ** int(raw.split("**")[1]) if "**" in raw else int(raw)
                        op, effective = f"% {v}", True
                    out.append({"file": p.relative_to(adapters.parent.parent).as_posix(), "line": i,
                                "text": line.strip()[:160], "op": op, "value": v, "changes_planned_seeds": effective})
    return out


#: Lines the regular expression matches that were read and do not reduce the seed itself. Each
#: keeps its reason. The seed still reaches the game in full there.
REVIEWED_NOT_REDUCTIONS = {
    ("ufa/adapters/xo_beta/hook/ufa_bridge.ts", "% 360"):
        "derives a drop heading in degrees from a hash of the seed. The reset seed itself is passed in full "
        "(adapter.py, seed & 0x7FFFFFFF)",
}


def reduce(n: int, red: dict[str, Any]) -> int:
    if red["op"].startswith("&"):
        return n & red["value"]
    return n % red["value"]


def reduction_check(slug: str, rnd: int, reductions: list[dict[str, Any]]) -> dict[str, Any]:
    """Section 5.3 item 5. Planned seeds reduced as the adapter reduces them must stay distinct and
    must not meet any used seed (every used seed is at most USED_SEED_CEILING, section 5.2)."""
    for r in reductions:
        why = REVIEWED_NOT_REDUCTIONS.get((r["file"], r["op"]))
        if why:
            r["changes_planned_seeds"] = False
            r["reviewed"] = why
    eff = [r for r in reductions if r["changes_planned_seeds"]]
    gs = game_seeds(slug, rnd)
    seeds = gs["episode_seeds"] + gs["launch_seeds"]
    problems = []
    for r in eff:
        red = [reduce(s, r) for s in seeds]
        if len(set(red)) != len(red):
            problems.append(f"{r['op']} at {r['file']}:{r['line']} makes two planned seeds equal")
        # a reduced used seed u stays u when u < modulus, so a reduced planned seed meets one only when
        # it falls at or below the ceiling (for a mask, used seeds below the mask are unchanged too)
        low = sorted(x for x in red if x <= USED_SEED_CEILING)
        if low:
            problems.append(f"{r['op']} at {r['file']}:{r['line']} brings planned seeds into the used range "
                            f"(lowest {low[0]})")
    return {"reductions": reductions, "effective": len(eff), "problems": problems, "ok": not problems}


# ====================================================================== the text search
TEXT_EXT = {".md", ".txt", ".json", ".jsonl", ".csv", ".tsv", ".log", ".yaml", ".yml", ".toml", ".ini", ".cfg",
            ".py", ".ps1", ".sh", ".bat", ".cmd", ".html", ".htm", ".xml", ".tex", ".bib", ".out", ".err",
            ".js", ".mjs", ".ts", ".gd", ".cs", ".c", ".h", ".cpp", ".qc", ".java", ".lua", ".tscn", ".tres",
            ".rst", ".conf", ".properties", ".manifest"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", "$recycle.bin", "system volume information"}
#: A planned number is 6 or 7 digits not next to another digit or a dot. It is skipped only when it
#: sits inside a run of hex digits at least HEX_RUN long that holds a letter, which is a hash (P1-9 4).
NUM = re.compile(rb"(?<![0-9.])(3[0-6][0-9]{4,5})(?![0-9])")
HEX_RUN = 12
_HEX = set(b"0123456789abcdefABCDEF")
#: The census span rule (census.py ``_SPAN`` and ``groups_in_text``), as section 5.3 item 3 asks. A span
#: is written "A to B" and counts only when it is at most SPAN_MAX_WIDTH wide, which is what a record of a
#: block of groups or seeds looks like. Wider spans, such as "500 to 512000" in a codec header, are not
#: span records.
SPAN = re.compile(rb"(?<![0-9.])([0-9]{3,7}) to ([0-9]{3,7})(?![0-9])")
SPAN_MAX_WIDTH = 400
WORDS = re.compile(rb"seed|group|launch|block|band|reserve", re.I)
#: Words that mark a JSON key, a CSV header or a table header as a group or seed column (P1-9 2).
KEY_WORDS = re.compile(r"seed|group|launch", re.I)


def _in_hash(line: bytes, a: int, b: int) -> bool:
    i, j = a, b
    while i > 0 and line[i - 1] in _HEX:
        i -= 1
    while j < len(line) and line[j] in _HEX:
        j += 1
    run = line[i:j]
    return len(run) >= HEX_RUN and any(c not in b"0123456789" for c in run)


def _g_form(line: bytes, a: int) -> bool:
    """The project's own cell notation g<group> (P1-9 3)."""
    return a >= 1 and line[a - 1:a] in (b"g", b"G") and (a < 2 or not chr(line[a - 2]).isalnum())
MAX_TEXT = 64 * 2 ** 20
MAX_GZ = 256 * 2 ** 20


def _iter_files(roots: Iterable[Path]) -> Iterator[Path]:
    for root in roots:
        for dp, dn, fn in os.walk(root):
            dn[:] = [d for d in dn if d.lower() not in SKIP_DIRS]
            for f in fn:
                yield Path(dp) / f


def _read(p: Path, stats: dict[str, int]) -> bytes | None:
    """Text files are read whole. A gzip file is read only when its name says it is a cache or a
    record (``cache``, ``rows``, ``census``, ``manifest``, ``ledger``, ``plan``). A stream file is
    matched by its file name only, as section 5.3 item 2 says."""
    name = p.name.lower()
    try:
        size = p.stat().st_size
    except OSError:
        return None
    if name.endswith(".gz"):
        if not any(w in name for w in ("cache", "rows", "census", "manifest", "ledger", "plan")):
            stats["gz_name_only"] += 1
            return None
        if size > MAX_GZ:
            stats["gz_too_big"] += 1
            return None
        try:
            with gzip.open(p, "rb") as f:
                stats["gz_read"] += 1
                return f.read()
        except (OSError, EOFError):
            stats["unreadable"] += 1
            return None
    if p.suffix.lower() not in TEXT_EXT:
        return None
    if size > MAX_TEXT:
        stats["text_too_big"] += 1
        return None
    try:
        b = p.read_bytes()
    except OSError:
        stats["unreadable"] += 1
        return None
    if b"\x00" in b[:8192]:
        return None
    stats["text_read"] += 1
    return b


def _cache_numbers(data: bytes) -> set[int]:
    """The group and seed fields of JSON rows, read as numbers (section 5.3 item 2)."""
    out: set[int] = set()

    def walk(o: Any) -> None:
        if isinstance(o, dict):
            for k, v in o.items():
                kl = str(k).lower()
                if ("group" in kl or "seed" in kl) and isinstance(v, (int, float)) and not isinstance(v, bool):
                    out.add(int(v))
                elif ("group" in kl or "seed" in kl) and isinstance(v, list):
                    out.update(int(x) for x in v if isinstance(x, (int, float)) and not isinstance(x, bool))
                walk(v)
        elif isinstance(o, list):
            for x in o:
                walk(x)
    for line in data.splitlines():
        line = line.strip()
        if not line.startswith((b"{", b"[")):
            continue
        try:
            walk(json.loads(line))
        except ValueError:
            continue
    return out


def _json_fields(data: bytes) -> set[int]:
    """Numbers under a key that names a seed, group or launch, in a whole JSON file (pretty printed
    arrays included) and in JSON lines (P1-9 2)."""
    out: set[int] = set()

    def num(x: Any) -> bool:
        return isinstance(x, (int, float)) and not isinstance(x, bool)

    def walk(o: Any, keyed: bool) -> None:
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, bool(KEY_WORDS.search(str(k))))
        elif isinstance(o, list):
            for x in o:
                walk(x, keyed)
        elif keyed and num(o):
            out.add(int(o))
    try:
        walk(json.loads(data), False)
        return out
    except ValueError:
        pass
    for line in data.splitlines():
        line = line.strip()
        if line.startswith((b"{", b"[")):
            try:
                walk(json.loads(line), False)
            except ValueError:
                continue
    return out


def _table_columns(data: bytes, sep: str) -> set[int]:
    """Numbers and narrow spans in CSV, TSV and Markdown table columns whose header names a seed,
    group or launch (P1-9 2)."""
    out: set[int] = set()
    lines = data.decode("utf-8", "replace").splitlines()
    cols: list[int] | None = None
    for line in lines:
        st = line.strip()
        if sep == "|" and not st.startswith("|"):
            cols = None                                          # a Markdown table ends at the first other line
            continue
        if not st:
            continue
        if cols is None:
            cells = [c.strip() for c in st.strip("|").split(sep)]
            cols = [i for i, c in enumerate(cells) if KEY_WORDS.search(c)]
            continue
        if sep == "|" and set(st) <= set("|-: "):
            continue
        cells = [c.strip() for c in st.strip("|").split(sep)]
        for i in cols:
            if i < len(cells):
                c = cells[i].encode()
                for m in SPAN.finditer(c):
                    a, b = int(m.group(1)), int(m.group(2))
                    if a < b <= a + SPAN_MAX_WIDTH:
                        out.update(range(a, b + 1))
                for m in re.finditer(rb"\d{6,7}", c):
                    out.add(int(m.group(0)))
    return out


def _maybe(data: bytes, nums: set[int], lo: int, hi: int) -> bool:
    """One pass over the whole file. True when a planned number, a span or a group or seed field
    could be in it, so the line by line pass is needed."""
    for m in NUM.finditer(data):
        if int(m.group(1)) in nums:
            return True
    for m in SPAN.finditer(data):
        a, b = int(m.group(1)), int(m.group(2))
        if a < b and a <= hi and b >= lo:
            return True
    return False


def search(planned: dict[int, list[str]], roots: list[Path], allowed: list[Path],
           log: Any = None) -> dict[str, Any]:
    """Section 5.3 items 2 to 4 over ``roots``. Returns every hit with its file and line."""
    nums = set(planned)
    lo, hi = min(nums), max(nums)
    allowed_s = [str(a.resolve()).lower() for a in allowed]
    stats = {"files": 0, "text_read": 0, "gz_read": 0, "gz_name_only": 0, "gz_too_big": 0, "text_too_big": 0,
             "unreadable": 0}
    hits: list[dict[str, Any]] = []
    allowed_hits: dict[str, int] = {}
    t0 = time.time()
    for p in _iter_files(roots):
        stats["files"] += 1
        if log and stats["files"] % 100000 == 0:
            log(f"  {stats['files']} files, {len(hits)} hits, {time.time() - t0:.0f} s")
        found: list[dict[str, Any]] = []
        bname = p.name.encode("utf-8", "replace")
        for m in NUM.finditer(bname):
            n = int(m.group(1))
            if n in nums and not _in_hash(bname, m.start(1), m.end(1)):
                found.append({"number": n, "where": "file name", "line": None})
        data = _read(p, stats)
        if data is not None and not _maybe(data, nums, lo, hi):
            data = None
        if data is not None:
            for ln, line in enumerate(data.splitlines(), 1):
                for m in NUM.finditer(line):
                    n = int(m.group(1))
                    if n not in nums or _in_hash(line, m.start(1), m.end(1)):
                        continue
                    if _g_form(line, m.start(1)):
                        found.append({"number": n, "where": "g form", "line": ln, "near_seed_words": True})
                    else:
                        found.append({"number": n, "where": "text", "line": ln,
                                      "near_seed_words": bool(WORDS.search(line))})
                for m in SPAN.finditer(line):
                    a, b = int(m.group(1)), int(m.group(2))
                    if a < b and a <= hi and b >= lo:
                        cov = sorted(n for n in nums if a <= n <= b)
                        if cov:
                            wide = b - a > SPAN_MAX_WIDTH
                            found.append({"number": cov[0], "covered": len(cov),
                                          "where": f"{'wide span' if wide else 'span'} {a} to {b}", "line": ln,
                                          "near_seed_words": bool(WORDS.search(line))})
            if p.suffix.lower() in (".jsonl", ".json") or p.name.lower().endswith((".jsonl.gz", ".json.gz")):
                for n in sorted(_json_fields(data) & nums):
                    found.append({"number": n, "where": "cache field", "line": None, "near_seed_words": True})
            sepk = {".csv": ",", ".tsv": "	", ".md": "|"}.get(p.suffix.lower())
            if sepk:
                for n in sorted(_table_columns(data, sepk) & nums):
                    found.append({"number": n, "where": "table column", "line": None, "near_seed_words": True})
        if not found:
            continue
        sp = str(p.resolve()).lower() if allowed_s else ""
        is_allowed = any(sp == a or sp.startswith(a.rstrip("/\\") + os.sep) for a in allowed_s)
        if is_allowed:
            allowed_hits[str(p)] = len(found)
            continue
        for h in found:
            h["file"] = str(p)
            h["is"] = planned.get(h["number"], [])
            hits.append(h)
    return {"stats": dict(stats, seconds=round(time.time() - t0, 1)), "hits": hits,
            "allowed_files_with_hits": allowed_hits}


# ====================================================================== the amended rule (5.3, amendment of 2026-11-14)
def name_is_hash(h: dict[str, Any]) -> bool:
    """A file name hit whose number sits inside a hash in the name (the rule of NUM)."""
    b = Path(str(h["file"]).replace("\\", "/")).name.encode("utf-8", "replace")
    found = False
    for m in NUM.finditer(b):
        if int(m.group(1)) == int(h["number"]):
            found = True
            if not _in_hash(b, m.start(1), m.end(1)):
                return False
    return found


def classify(hits: list[dict[str, Any]]) -> dict[str, Any]:
    """Split hits into STRUCTURED (a group or seed field of a JSON or cache row, a file name, a span
    record), SEED WORD text hits (a line that also carries a seed, group, launch, block, band or reserve
    word) and OTHER text hits, which are kept only as counts per file and per value."""
    structured, seedword, wide = [], [], []
    other: dict[str, dict[str, int]] = {}
    for h in hits:
        w = str(h.get("where"))
        if w == "file name" and name_is_hash(h):
            continue
        if w in ("cache field", "file name", "g form", "table column") or w.startswith("span "):
            structured.append(h)
        elif h.get("near_seed_words"):
            seedword.append(h)
        elif w.startswith("wide span"):
            wide.append(h)
        else:
            f = other.setdefault(str(h["file"]), {})
            f[str(h["number"])] = f.get(str(h["number"]), 0) + 1
    return {"structured": structured, "seed_word": seedword, "wide_spans": wide, "other_counts": other,
            "other_total": sum(sum(v.values()) for v in other.values())}


def _norm(p: str) -> str:
    return str(p).replace("\\", "/").lower()


def judge(cls: dict[str, Any], dispositions: dict[str, Any] | None, file_sha=None) -> dict[str, Any]:
    """Section 5.3 as amended. CLEAN when there is no structured hit and every seed word hit carries a
    disposition that says it is not a use of the number as a seed or group. A per hit disposition names
    the path, the line and the value. A group disposition covers every seed word hit of one file and is
    valid only for machine generated third party content whose file still has the recorded sha256."""
    if file_sha is None:
        from .hashing import sha256_file as file_sha
    d = dispositions or {}
    per = {}
    for e in d.get("entries") or []:
        per[(_norm(e["path"]), int(e["line"]), int(e["value"]))] = e
    groups = {}
    for gd in d.get("groups") or []:
        groups[_norm(gd["path"])] = gd
    group_ok: dict[str, bool] = {}
    undisposed, doubtful = [], []
    for h in cls["seed_word"]:
        key = (_norm(h["file"]), int(h.get("line") or 0), int(h["number"]))
        e = per.get(key)
        if e is not None:
            if e.get("not_a_seed") is not True or not str(e.get("reason") or "").strip():
                doubtful.append({**h, "why": "the disposition does not say it is not a seed, or gives no reason"})
            continue
        gd = groups.get(_norm(h["file"]))
        if gd is not None:
            if key[0] not in group_ok:
                try:
                    now_sha = file_sha(h["file"])
                except OSError:
                    now_sha = None
                group_ok[key[0]] = (gd.get("third_party_machine_generated") is True and gd.get("not_a_seed") is True
                                    and bool(str(gd.get("reason") or "").strip()) and now_sha == gd.get("sha256"))
            if not group_ok[key[0]]:
                doubtful.append({**h, "why": "the group disposition is not valid (third party flag, reason or the "
                                             "file hash no longer matches)"})
            continue
        undisposed.append(h)
    clean = not cls["structured"] and not undisposed and not doubtful
    return {"clean": clean, "structured": len(cls["structured"]), "seed_word": len(cls["seed_word"]),
            "wide_spans_listed": len(cls.get("wide_spans") or []),
            "undisposed": undisposed, "doubtful": doubtful, "other_text_hits": cls["other_total"],
            "group_dispositions_valid": group_ok}
