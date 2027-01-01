"""ためてきた記録が、GitHub の一時的なエラーで失われないことを確かめる。

    python tests/test_release_store.py

scripts/release_upload.sh・release_download.sh と、daily-digest.yml の「前回までの記録を取ってくる」を、にせの gh で動かす。
（2026-12-31 と 2027-01-01 に、置き換えの途中の HTTP 500 で記録が消え、次の実行が初回扱いで作り直した）
"""
import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UP, DOWN = ROOT / "scripts/release_upload.sh", ROOT / "scripts/release_download.sh"
# $T/rel が Releases。FAIL="down:2 delete:1" なら、その操作の最初の n 回を HTTP 500 にする。
# delete と patch は「実際には済んだのに 500 が返る」（FAIL_AFTER）も試せる
GH = r'''#!/usr/bin/env python3
import fnmatch, os, shutil, sys
from pathlib import Path
T, a = Path(os.environ["T"]), sys.argv[1:]
rel = T / "rel"
op = "delete" if "DELETE" in a else "patch" if "PATCH" in a else "issues" if a[0] == "api" else a[1]
with open(T / "calls", "a") as f:
    f.write(op + "\n")
n = (T / "calls").read_text().split().count(op)
def bad(var):
    return n <= dict((k, int(v)) for k, v in (x.split(":") for x in os.environ.get(var, "").split())).get(op, 0)
def die(msg="HTTP 500"):
    print(msg, file=sys.stderr); sys.exit(1)
if op != "issues" and not rel.exists(): die("release not found")
if bad("FAIL"): die()
if op == "view":
    for p in sorted(rel.iterdir()):
        print(f"{p.name}\tasset/{p.name}" if "apiUrl" in a[-1] else p.name)
elif op == "upload":
    shutil.copy(a[-1], rel)
elif op == "download":
    pats = [a[i + 1] for i, x in enumerate(a) if x == "--pattern"]
    for p in rel.iterdir():
        if any(fnmatch.fnmatch(p.name, q) for q in pats): shutil.copy(p, a[a.index("--dir") + 1])
elif op == "delete":
    (rel / a[-1].split("/")[-1]).unlink()
elif op == "patch":
    (rel / a[a.index("PATCH") + 1].split("/")[-1]).rename(rel / a[-1].split("=")[1])
elif op == "issues":
    print("2027-01-01T01:31:25Z")
if bad("FAIL_AFTER"): die()
'''


def run(script: str, rel: dict | None, **env):
    """script を動かし、(終了コード, 出力, Releases の中身, build の中身) を返す"""
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / "bin").mkdir()
        (t / "work/build").mkdir(parents=True)
        for name, body in (("gh", GH), ("sleep", "#!/bin/bash\n"), ("git", "#!/bin/bash\n"), ("python", '#!/bin/bash\necho "python $*"\n')):
            (t / "bin" / name).write_text(body)
            (t / "bin" / name).chmod(0o755)
        if rel is not None:
            (t / "rel").mkdir()
            for k, v in rel.items():
                (t / "rel" / k).write_text(v)
        (t / "work/scripts").symlink_to(ROOT / "scripts")
        (t / "work/a.json").write_text("新")
        p = subprocess.run(["bash", "-e", "-c", script], cwd=t / "work", capture_output=True, text=True,
                           env={"PATH": f"{t}/bin:{os.environ['PATH']}", "T": tmp, "RUNNER_TEMP": tmp, "LATEST_TAG": "data-latest", "LABEL": "x", **env})
        files = lambda d: {x.name: x.read_text() for x in d.iterdir() if x.is_file()} if d.exists() else None  # noqa: E731
        return p.returncode, p.stdout + p.stderr, files(t / "rel"), files(t / "work/build")


# ---- 置く
up = f"{UP} data-latest a.json"
for kind, env in (("ふつう", {}), ("アップロードが1回失敗", {"FAIL": "upload:1"}), ("消す前に500", {"FAIL": "delete:1"}), ("消したあとに500", {"FAIL_AFTER": "delete:1"}),
                  ("名前を戻すとき500", {"FAIL": "patch:1"}), ("名前を戻したあとに500", {"FAIL_AFTER": "patch:1"}), ("一覧が500", {"FAIL": "view:1"})):
    rc, out, rel, _ = run(up, {"a.json": "旧", "b.json": "他"}, **env)
    assert rc == 0 and rel == {"a.json": "新", "b.json": "他"}, (kind, rc, rel, out)
assert run(up, {})[2] == {"a.json": "新"}, "初めてのファイルも置ける"
for op in ("upload", "delete", "patch", "view"):
    rc, out, rel, _ = run(up, {"a.json": "旧"}, FAIL=f"{op}:9")
    assert rc == 1 and {"旧", "新"} & set(rel.values()), (op, "ずっと失敗しても新旧どちらかが残る", rel)
    got = run(f"{DOWN} data-latest build a.json", rel)
    assert got[0] == 0 and got[3]["a.json"] in ("旧", "新"), (op, "残ったほうを次の実行が取れる", got)

# ---- 取る
need, new_ok, opt = f"{DOWN} data-latest build a.json 'k_*'", f"{DOWN} --new-ok data-latest build a.json", f"{DOWN} --optional data-latest build a.json"
store = {"a.json": "旧", "k_1": "1", "k_2": "2", "other": "x"}
assert run(need, store)[0] == 0 and run(need, store)[3] == {"a.json": "旧", "k_1": "1", "k_2": "2"}
assert run(need, store, FAIL="download:2")[0] == 0, "一時的なら取り直す"
assert run(need, store, FAIL="download:3")[0] == 1, "取れなければ止まる"
assert run(need, store, FAIL="view:3")[0] == 1
assert run(need, {"a.json": "旧"})[0] == 3, "あるはずのものが無ければ止まる"
assert run(need, None)[0] == 0, "Releases 自体が無い試運転は初回として進む"
assert run(need, {**store, "a.json.new": "新"})[3]["a.json"] == "旧", "元の名前があればそちら"
assert run(new_ok, {})[0] == 0 and run(new_ok, store, FAIL="download:3")[0] == 1
assert run(opt, {})[0] == 0 and run(opt, store, FAIL="download:3")[0] == 0

# ---- 毎朝の変化: 無いときだけ履歴から作り直す
body = (ROOT / ".github/workflows/daily-digest.yml").read_text(encoding="utf-8").split("- name: 前回までの記録を取ってくる\n")[1].split("run: |\n")[1].split("\n\n")[0]
fetch = "\n".join(x[10:] for x in body.splitlines()).replace("${{ github.event.inputs.rebuild }}", "").replace("${{ github.repository }}", "o/r")
S = {"digest_state.json.gz": "x"}
rc, out, _, got = run(fetch, S)
assert rc == 0 and got == S and "rebuild" not in out, out
rc, out, _, _ = run(fetch, S, FAIL="download:3")
assert rc == 1 and "rebuild" not in out, out
rc, out, _, _ = run(fetch, {})
assert rc == 0 and "digest.py rebuild --last-issue 2027-01-01T01:31:25Z" in out, out

# ---- どのワークフローも、消してから置く・取れなければ初回、に戻っていないこと
for f in (ROOT / ".github/workflows").glob("*.yml"):
    t = f.read_text(encoding="utf-8")
    assert "gh release upload" not in t and "gh release download" not in t, f"{f.name}: scripts/release_upload.sh / release_download.sh を使う"
print("ok")
