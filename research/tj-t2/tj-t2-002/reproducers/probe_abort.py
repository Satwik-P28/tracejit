import json, os, pathlib, shutil, subprocess, sys, threading, time
BIN=os.environ["BIN"]; FIX="/tmp/tj-t2/create_demo"
ROOT=pathlib.Path(os.environ["T2ROOT"]); WORK=ROOT/"work"; ORA=ROOT/"oracle"; CACHE=ROOT/"cache"
N=int(os.environ.get("TRIALS","500")); MAXD=min(int(os.environ.get("MAXDUMPS","5")),N)
ONLY=os.environ.get("ONLY","")
OUT=pathlib.Path(os.environ.get("DUMPDIR",str(ROOT/"dumps")))
shutil.rmtree(ROOT, ignore_errors=True)
for d in (WORK,ORA,OUT): d.mkdir(parents=True)

def env(extra=None):
    e=dict(os.environ); e["TRACEJIT_CACHE_DIR"]=str(CACHE)
    for k in [k for k in e if k.startswith("TRACEJIT_TEST_")]: del e[k]
    e.update(extra or {}); return e

def run(extra=None, timeout=180):
    return subprocess.run([BIN,"run","--admission","always","--json","--",FIX], cwd=str(WORK),
        env=env(extra), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)

def rep(p):
    try: r=json.loads(p.stdout)
    except Exception:
        return {"decision":"ERROR","exit":p.returncode,"stdout":"","stderr":p.stderr.decode("utf-8","replace")}
    return {"decision":r.get("cache_decision"),"eligible":r.get("eligible_for_reuse"),
            "exit":r.get("exit_code"),"stdout":bytes(r.get("stdout_bytes") or []).decode("utf-8","replace"),
            "kind":r.get("kind")}

def listing(root, depth=0):
    rows=[]
    try: entries=sorted(os.listdir(root))
    except OSError as exc: return [{"path":str(root),"error":str(exc)}]
    for name in entries:
        p=os.path.join(root,name)
        try: st=os.lstat(p)
        except OSError as exc: rows.append({"path":p,"error":str(exc)}); continue
        row={"path":p,"ino":st.st_ino,"nlink":st.st_nlink,"mode":oct(st.st_mode&0o7777),"size":st.st_size,"mtime_ns":st.st_mtime_ns,"dir":os.path.isdir(p)}
        if os.path.isdir(p) and depth<2: row["contents"]=listing(p,depth+1)
        elif os.path.isfile(p) and st.st_size<=256:
            try: row["bytes"]=pathlib.Path(p).read_bytes().decode("utf-8","replace")
            except OSError as exc: row["bytes"]="<read error %s>"%exc
        rows.append(row)
    return rows

def intents():
    out=[]
    try: names=sorted(os.listdir(CACHE))
    except OSError: return out
    for name in names:
        if name.startswith("restore-intent"):
            p=CACHE/name
            try: out.append({"name":name,"json":json.loads(p.read_text())})
            except Exception as exc: out.append({"name":name,"error":str(exc)})
    return out

def clear():
    for q in WORK.glob("out.txt"): q.unlink()
    for q in WORK.glob(".w*"): q.unlink()

clear(); p=subprocess.run([FIX],cwd=str(WORK),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE)
ORACLE={"exit":p.returncode,"stdout":p.stdout.decode()}
print("ORACLE",json.dumps(ORACLE),flush=True)
clear(); cold=rep(run())
print("COLD",json.dumps(cold),flush=True)
if not cold.get("eligible"): print("BLOCKED: cold record is not eligible"); sys.exit(2)

INDICES=[int(x) for x in ONLY.split(",")] if ONLY else list(range(N))
stats={"trials":0,"reused_clean":0,"reused_foreign_at_exit":0,"refused":0,"error":0}
aborts=[]; sched=[]
for i in INDICES:
    clear()
    stop=threading.Event(); det={"creates":0}; watch={"on":False,"events":[]}
    def writer(i=i):
        tmp=WORK/(".w%d"%i)
        while not stop.is_set():
            try:
                fd=os.open(tmp,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o644); os.write(fd,b"X"*16); os.close(fd)
                os.replace(tmp,WORK/"out.txt"); det["creates"]+=1
            except (FileExistsError,FileNotFoundError,PermissionError): pass
    def watcher():
        last=None
        while watch["on"]:
            rows=[]
            try:
                for name in sorted(os.listdir(WORK)):
                    if name!="out.txt" and not name.startswith(".tracejit-restore-backup"): continue
                    p2=os.path.join(WORK,name); st=os.lstat(p2); sub=""
                    if os.path.isdir(p2):
                        try: sub=",".join(sorted(os.listdir(p2)))
                        except OSError: sub="?"
                    rows.append((name,st.st_ino,st.st_nlink,oct(st.st_mode&0o7777),sub))
            except OSError: rows=[("?",)]
            sig=tuple(rows)
            if sig!=last: watch["events"].append({"t":time.monotonic(),"rows":[list(r) for r in rows]}); last=sig
            time.sleep(0.0005)
    wth=threading.Thread(target=watcher,daemon=True); watch["on"]=True; wth.start()
    th=threading.Thread(target=writer,daemon=True)
    delay=(i%20)/1000.0
    timer=threading.Timer(delay,th.start); timer.start()
    t0=time.monotonic(); p=run(); elapsed=time.monotonic()-t0
    stop.set(); timer.join()
    if th.ident is not None: th.join(timeout=5)
    watch["on"]=False; wth.join(timeout=2)
    r=rep(p); stats["trials"]+=1
    row={"i":i,"delay_ms":delay*1000,"elapsed_ms":round(elapsed*1000,1),"decision":r["decision"],"exit":r["exit"]}
    try:
        st=(WORK/"out.txt").stat(); row["nlink_tail"]=st.st_nlink; row["ino"]=st.st_ino
    except OSError: row["ino"]=None
    if r["decision"]=="Reused":
        txt=""
        try: txt=(WORK/"out.txt").read_bytes()[:4].decode()
        except OSError: pass
        if txt=="RRRR": stats["reused_clean"]+=1; row["outcome"]="reused_clean"
        else: stats["reused_foreign_at_exit"]+=1; row["outcome"]="reused_foreign"
    elif r["decision"]=="ERROR":
        stats["error"]+=1; row["outcome"]="error"
        dump={"trial":i,"supervisor_pid":None,"returncode":p.returncode,"stderr":r["stderr"],
              "stdout_len":len(p.stdout),"work_listing":listing(WORK),"intents":intents(),
              "events":[[round(e["t"]-t0,4),e["rows"]] for e in watch["events"]][-80:],
              "writer_creates":det["creates"]}
        aborts.append(dump)
        (OUT/("abort-%d.json"%i)).write_text(json.dumps(dump,indent=1))
        print("ABORT",i,json.dumps({"rc":p.returncode,"stderr":r["stderr"][:400]}),flush=True)
        if len(aborts)>=MAXD: sched.append(row); break
    else: stats["refused"]+=1; row["outcome"]="refused"
    sched.append(row)
print("STATS",json.dumps(stats),flush=True)
print("ABORT_TRIALS",json.dumps([a["trial"] for a in aborts]),flush=True)
print("SCHEDULE",json.dumps(sched),flush=True)
