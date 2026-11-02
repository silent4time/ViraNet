"""'Build app' button: runs Gradle on this server with the backend URL / app name / icon baked in."""
import os, pathlib, shutil, subprocess, threading, time
from . import db

ANDROID_DIR = pathlib.Path(os.environ.get("VIRA_ANDROID_DIR",
                           pathlib.Path(__file__).resolve().parents[2] / "android"))
OUT_DIR = db.DATA_DIR / "builds"; OUT_DIR.mkdir(exist_ok=True)
_running = threading.Lock()

def start():
    if not _running.acquire(blocking=False):
        return None
    bid = db.q("INSERT INTO builds(status,created,log) VALUES('running',?,'')", (time.time(),))
    threading.Thread(target=_run, args=(bid,), daemon=True).start()
    return bid

def _run(bid):
    logf = OUT_DIR / f"build-{bid}.log"
    try:
        s = db.all_settings()
        icon = db.DATA_DIR / s["app_icon"] if s.get("app_icon") else None
        dst = ANDROID_DIR / "main/src/skeleton/res/drawable-nodpi/app_icon.png"
        if icon and icon.exists():
            shutil.copy(icon, dst)
        cmd = ["./gradlew", "--no-daemon", ":main:assembleSkeletonOvpn2Debug",
               f"-PviraBackendUrl={s['backend_public_url'].rstrip('/')}",
               f"-PviraAppName={s['app_name']}", f"-PviraPackage={s['app_package']}"]
        env = dict(os.environ)
        with open(logf, "w") as lf:
            lf.write("$ " + " ".join(cmd) + "\n"); lf.flush()
            rc = subprocess.call(cmd, cwd=ANDROID_DIR, stdout=lf, stderr=subprocess.STDOUT, env=env)
        apk = next(iter((ANDROID_DIR / "main/build/outputs/apk/skeletonOvpn2/debug").glob("*.apk")), None)
        if rc == 0 and apk:
            out = OUT_DIR / f"viravpn-{bid}.apk"; shutil.copy(apk, out)
            db.q("UPDATE builds SET status='success',finished=?,apk=? WHERE id=?", (time.time(), out.name, bid))
        else:
            db.q("UPDATE builds SET status='failed',finished=? WHERE id=?", (time.time(), bid))
    except Exception as e:
        with open(logf, "a") as lf: lf.write(f"\nERROR: {e}\n")
        db.q("UPDATE builds SET status='failed',finished=? WHERE id=?", (time.time(), bid))
    finally:
        _running.release()

def log(bid, tail=20000):
    f = OUT_DIR / f"build-{bid}.log"
    return f.read_text(errors="replace")[-tail:] if f.exists() else ""
