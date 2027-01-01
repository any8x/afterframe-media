"""Publishes the channel's own videos on its own Instagram account at their time. Only the official interface is used.
Branch `queue`: posts and videos, encrypted. Branch `now`: the one video Instagram is fetching, for minutes. Branch `state`: what happened."""
import datetime, hashlib, json, os, re, secrets, subprocess, sys, time, urllib.error, urllib.parse, urllib.request

REPO, CHECK = os.environ.get("GITHUB_REPOSITORY", ""), sys.argv[1:] == ["check"]
EARLY, LATE = 3 * 3600, 20 * 3600      # looks this far ahead and waits; later than this nothing is published any more
API = os.environ.get("AFTERFRAME_API", "https://graph.facebook.com/v27.0")
now = time.time


def git(*a, data=None, text=True):
    r = subprocess.run(["git", "-c", "user.name=afterframe", "-c", "user.email=noreply@github.com", *a], input=data, capture_output=True, text=text)
    if r.returncode: raise RuntimeError(f"git {a[0]}: {(r.stderr if text else r.stderr.decode())[-200:]}")
    return r.stdout.strip() if text else r.stdout


def fetch(b):
    try: git("fetch", "-q", "--depth=1", "--filter=blob:none", "origin", f"+refs/heads/{b}:refs/remotes/origin/{b}"); return True
    except RuntimeError: return False


def write(b, F):
    """The branch holds exactly these files afterwards, without a history."""
    T = "".join(f"100644 blob {git('hash-object', '-w', '--stdin', data=d, text=False).decode().strip()}\t{n}\n" for n, d in F.items())
    git("push", "-q", "--force", "origin", f"{git('commit-tree', git('mktree', data=T), '-m', 'Current state')}:refs/heads/{b}")


def opened(data):
    r = subprocess.run(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-pass", "env:AFTERFRAME_KEY"], input=data, capture_output=True)
    if r.returncode: raise SystemExit("The secret AFTERFRAME_KEY is missing or is not the right one.")
    return r.stdout


def call(path, token, body=None, **q):
    d = urllib.parse.urlencode(body).encode() if body is not None else None
    try: return json.load(urllib.request.urlopen(urllib.request.Request(f"{API}/{path}" + ("?" + urllib.parse.urlencode(q) if q else ""), d, {"Authorization": "Bearer " + token}), timeout=60))
    except urllib.error.HTTPError as e:
        try: m = json.load(e).get("error", {})
        except ValueError: m = {}
        raise RuntimeError(f"Instagram: {m.get('message', 'no explanation')} (HTTP {e.code}, code {m.get('code')})".replace(token, "***"))


def patient(f, n=4):
    for k in range(n):
        try: return f()
        except (RuntimeError, OSError):
            if k == n - 1: raise
            time.sleep(10 * 3 ** k)


def plain(t): return re.sub(r"\W+", " ", t.lower()).strip()[:80]
def wait(t):
    while (d := t - now()) > 0: time.sleep(min(d, 60))


def main():
    if not fetch("queue"): print("nothing is waiting"); return 0
    B = json.loads(opened(git("cat-file", "blob", "origin/queue:posts.bin", text=False))); T, me = B["token"], B["account"]; print("::add-mask::" + T)
    state = json.loads(git("cat-file", "blob", "origin/state:state.json")) if fetch("state") else dict(tried=[], log=[]); bad = 0

    def note(p, m):
        print(p["id"], m); state["log"] = (state["log"] + [dict(time=datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), post=p["id"], what=m)])[-200:]
        patient(lambda: write("state", {"state.json": json.dumps(state, indent=1).encode()}))

    there = {plain(m.get("caption") or "") for m in patient(lambda: call(f"{me}/media", T, fields="caption", limit=100))["data"]}
    P = sorted(B["posts"], key=lambda p: p["when"]); due = [p for p in P if plain(p["caption"]) not in there and (now() - LATE < p["when"] <= now() + EARLY or CHECK and p["when"] > now())][:1 if CHECK else None]
    if not due: print("nothing is due")
    for p in due:
        if p["id"] in state["tried"]: print(p["id"], "was already sent once and is not on the account; not repeated"); bad = 1; continue
        name = secrets.token_hex(12) + ".mp4"
        try:
            v = opened(patient(lambda: git("cat-file", "blob", "origin/queue:" + p["file"], text=False)))
            if hashlib.sha256(v).hexdigest() != p["sha"]: raise RuntimeError("the video is damaged")
            if not CHECK: wait(p["when"] - 240)
            patient(lambda: write("now", {name: v})); url = f"https://raw.githubusercontent.com/{REPO}/now/{name}"
            for k in range(3):
                c = patient(lambda: call(f"{me}/media", T, dict(media_type="REELS", video_url=url, caption=p["caption"], thumb_offset=p["cover"], share_to_feed="true")))["id"]; t = now(); s = {}
                while now() - t < 900:
                    time.sleep(8); s = patient(lambda: call(c, T, fields="status_code,status"))
                    if s.get("status_code") != "IN_PROGRESS": break
                if s.get("status_code") == "FINISHED": break
            else: raise RuntimeError(f"Instagram did not take the video: {s.get('status')}")
            if CHECK: note(p, "trial: Instagram has taken the video, nothing was published"); continue
            wait(p["when"]); state["tried"].append(p["id"]); note(p, "publishing")      # stored before it is sent: never twice
            note(p, "published " + str(call(f"{me}/media_publish", T, dict(creation_id=c)).get("id")))
        except (RuntimeError, OSError) as e: bad = 1; note(p, f"{'trial ' if CHECK else ''}failed: {str(e).replace(T, '***')}")
        finally: patient(lambda: write("now", {"README.md": b"Videos lie here only for the minutes in which Instagram fetches them.\n"}))
    return bad


if __name__ == "__main__": sys.exit(main())
