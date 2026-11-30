"""Test-only guest filesystem exchange; all disks are disposable regular files."""
import os, pathlib, re, shutil, struct, subprocess, sys, time, zipfile
import pexpect
import pyte

work = pathlib.Path(sys.argv[1]).resolve()
kind, slug, variant, shift, module = sys.argv[2:]
module = str(pathlib.Path(module).resolve())
tool = str(pathlib.Path("build-historical/exchange").resolve())
volume = work / "volume.img"
size = 1474560 if slug == "fat12" else (255*128*128 if slug == "cpm" else 16*1024*1024)
with volume.open("wb") as f:
    f.truncate(size)
def check(stage):
    subprocess.run([tool,stage,module,slug,variant,shift,str(volume)],check=True)
check("prepare")
def download(url, path):
    subprocess.run(["curl","--fail","--location","--retry","2","--max-time","180","-o",str(path),url],check=True)
    subprocess.run(["sha256sum",str(path)],check=True)

def partition(type_byte):
    image = work / "exchange.img"
    start, count = 63, size//512
    def chs(lba):
        c,r = divmod(lba,16*63)
        h,s = divmod(r,63)
        return bytes([h,(s+1)|((c>>2)&192),c&255])
    mbr=bytearray(512)
    mbr[446:462]=bytes([0])+chs(start)+bytes([type_byte])+chs(start+count-1)+struct.pack("<II",start,count)
    mbr[510:512]=b"\x55\xaa"
    with image.open("wb") as f:
        f.write(mbr);f.seek(start*512)
        with volume.open("rb") as source: shutil.copyfileobj(source,f)
        f.truncate(((start+count+1007)//1008)*1008*512)
    return image
def recover(image):
    with image.open("rb") as f:
        f.seek(63*512);data=f.read(size)
    if len(data)!=size: raise RuntimeError("truncated guest disk")
    volume.write_bytes(data)

def run_guest(command, dos=False):
    env=dict(os.environ,TERM="xterm")
    screen=pyte.Screen(80,25)
    stream=pyte.Stream(screen)
    log=(work/"console.log").open("w",encoding="utf-8")
    child=pexpect.spawn(command[0],command[1:],env=env,encoding="utf-8",
                        codec_errors="replace",dimensions=(25,80),timeout=1)
    child.logfile_read=log
    def read(seconds):
        until=time.monotonic()+seconds
        while time.monotonic()<until:
            try: stream.feed(child.read_nonblocking(65536,timeout=0.25))
            except pexpect.TIMEOUT: pass
        return "\n".join(screen.display)
    def send(line):
        for ch in line:
            child.send(ch);time.sleep(0.035)
        child.send("\r")
    try:
        if dos:
            for _ in range(70):
                out=read(2)
                if re.search(r"(?m)^\s*[A-Z](?::\\?|:\\[^>]*)?>\s*$",out): break
                if re.search(r"(date|time).*[:?]",out,re.I): send("")
            else: raise RuntimeError("DOS prompt not reached")
            drive="B:" if slug=="fat12" else "C:"
            send("VER");read(2)
            send("COPY /B "+drive+"\\HOST.BIN "+drive+"\\GUEST.BIN");read(8)
            send("DIR "+drive);read(4)
        else:
            for _ in range(100):
                out=read(2)
                if re.search(r"(?m)^\s*(?:[^#\n]*[ ]+)?#\s*$",out): break
                if re.search(r"(?im)login:\s*$",out):
                    send("root");read(3)
            else: raise RuntimeError("MINIX root prompt not reached")
            for line in ["uname -a","mkdir /mnt/exchange",
                         "mount /dev/c0d1p0 /mnt/exchange",
                         "cp /mnt/exchange/HOST.BIN /mnt/exchange/GUEST.BIN",
                         "sync","umount /dev/c0d1p0","sync"]:
                send(line);read(4)
        (work/"screen.txt").write_text(read(2))
    finally:
        (work/"screen.txt").write_text("\n".join(screen.display))
        child.terminate(force=True);log.close()
        print("Guest final screen:\n"+"\n".join(screen.display),flush=True)

if kind=="cpm":
    z=work/"z80pack"
    subprocess.run(["git","clone","--quiet","https://github.com/udo-munk/z80pack.git",str(z)],check=True)
    subprocess.run(["git","-C",str(z),"checkout","--quiet","91fd28eb04e675c2127df88ed3f40675e15282e2"],check=True)
    # Isolate the guest: no auxiliary named-pipe helpers or TCP/IP listeners.
    config=z/"cpmsim/srcsim/sim.h"
    config.write_text(re.sub(r"(?m)^#define (PIPES|NETWORKING)\b.*$",r"/* disabled \1 for isolated filesystem test */",config.read_text()))
    # Upstream file-backed auxiliary fallback uses the old CPU-state name.
    # This is an emulator I/O build correction only, not a BDOS/disk change.
    aux=z/"cpmsim/srcsim/simio.c"
    aux.write_text(aux.read_text().replace("cpu_state = STOPPED;","cpu_state = ST_STOPPED;"))
    subprocess.run(["make","-C",str(z/"cpmsim/srcsim"),"-j2"],check=True)
    disks=z/"cpmsim/disks"
    shutil.copyfile(disks/"library/cpm22-62khd.dsk",disks/"drivea.dsk")
    shutil.copyfile(volume,disks/"drivei.dsk")
    with (work/"console.log").open("w") as log:
        child=pexpect.spawn(str(z/"cpmsim/cpmsim"),cwd=str(z/"cpmsim"),encoding="utf-8",timeout=90)
        child.logfile_read=log
        try:
            child.expect(r"A>")
            child.send("PIP I:GUEST.BIN=I:HOST.BIN[O]\r")
            child.expect(r"A>")
            child.send("DIR I:\r");child.expect(r"A>")
            child.send("BYE\r");child.expect(pexpect.EOF)
        finally:
            child.close(force=True);log.flush()
            print((work/"console.log").read_text(errors="replace"),flush=True)
    shutil.copyfile(disks/"drivei.dsk",volume)
else:
    common=["qemu-system-i386","-machine","pc","-m","32","-display","curses",
            "-net","none","-monitor","none","-serial","none","-no-reboot"]
    if kind=="dos":
        boot=work/"boot.ima"
        download("https://felsqualle.com/posts/2024/05/the-broken-source-code-for-ms-dos-4-has-been-restored/msdos400_1440.ima",boot)
        args=common+["-drive",f"file={boot},format=raw,if=floppy,index=0","-boot","a"]
        if slug=="fat12":
            args+=["-drive",f"file={volume},format=raw,if=floppy,index=1,cache=writethrough"]
            image=None
        else:
            image=partition(4)
            args+=["-drive",f"file={image},format=raw,if=ide,index=0,cache=writethrough"]
        run_guest(args,dos=True)
    else:
        archive=work/"guest.zip"
        name="minix2.img.zip" if kind=="minix2" else "minix3.1.0-book-version-harddisk.img.zip"
        tag="0.0.2" if kind=="minix2" else "0.0.1"
        download(f"https://github.com/o-oconnell/minixfromscratch/releases/download/{tag}/{name}",archive)
        boot=work/"boot.img"
        with zipfile.ZipFile(archive) as z:
            files=[x for x in z.namelist() if x.lower().endswith(".img")]
            if len(files)!=1: raise RuntimeError(f"unexpected archive: {files}")
            with z.open(files[0]) as f,boot.open("wb") as b: shutil.copyfileobj(f,b)
        if kind=="minix2":
            # MINIX 2 boot code uses legacy IDE/BIOS assumptions. Disable
            # ACPI and use a small memory configuration.
            common[common.index("-m")+1]="16"
            common+=["-no-acpi"]
        image=partition(0x81)
        run_guest(common+["-drive",f"file={boot},format=raw,if=ide,index=0",
            "-drive",f"file={image},format=raw,if=ide,index=1,cache=writethrough","-boot","c"])
    if image is not None: recover(image)
check("verify")
print(f"PASS: {kind} guest copied exact payload on {slug}, zone shift {shift}")
