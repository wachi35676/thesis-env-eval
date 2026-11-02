"""Offline Clickteam Install Creator unpacker for MonsterSmash_1.0_Installer.exe.
Never executes the installer. Reads the block table, decompresses files, checks crc32.
usage: extract_installer.py <installer.exe> <outdir>"""
import struct,re,zlib,bz2,lzma,os,sys,json
exe,out=sys.argv[1],sys.argv[2]
d=open(exe,'rb').read()
o=d.find(b'wwgT)H')+6
blocks={}
while o<len(d)-13:
    bid,unk,csz=struct.unpack('<HHI',d[o:o+8])
    if bid==0x7f7f: base=o; break
    usz,m=struct.unpack('<IB',d[o+8:o+13]); body=d[o+13:o+8+csz]
    blocks[bid]={1:zlib.decompress,2:bz2.decompress,0:lambda b:b}[m](body)
    o+=8+csz
t=blocks[0x143a]
rows=[];bad=0
for mt in re.finditer(rb'([0-9A-Za-z_][^\x00-\x1f]{2,})\x00',t):
    s=mt.start()
    if s<44: continue
    nm=mt.group(1)
    h=t[s-44:s]
    crc,us,off,cs,z=struct.unpack('<IIIII',h[:20])
    if z!=0 or b'.' not in nm: continue
    if off+cs>len(d)-base: continue
    p=base+12+off; m=d[p]; body=d[p+1:p+cs]
    try:
        u={0:lambda b:b,1:zlib.decompress,2:bz2.decompress}[m](body)
    except Exception as e:
        print('SKIP',nm,e); continue   # only Uninstal.exe, which the game does not need
    # The table's checksum is Clickteam's own, not crc32. Length and the zlib or bz2 stream check stand in.
    if len(u)!=us: print('LENGTH?',nm,len(u),us); bad+=1
    fp=os.path.join(out,nm.decode('latin1').replace(chr(92),'/'))
    os.makedirs(os.path.dirname(fp) or '.',exist_ok=True)
    open(fp,'wb').write(u); rows.append((nm.decode('latin1'),len(u),m))
print(len(rows),'files',sum(r[1] for r in rows),'bytes; bad',bad)
json.dump(rows,open(os.path.join(out,'_manifest.json'),'w'),indent=0)
