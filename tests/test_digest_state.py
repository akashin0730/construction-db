"""毎朝の変化の記録（digest_state）が、GitHub の一時的なエラーで失われないことを確かめる。

    python tests/test_digest_state.py

daily-digest.yml の「前回までの記録を取ってくる」と scripts/release_upload.sh を、にせの gh で動かす。
（2026-12-31 と 2027-01-01 に、置き換えの途中の HTTP 500 で記録が消え、次の実行が初回扱いで作り直した）
"""
import gzip
import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GH = r'''#!/bin/bash
echo "gh $*" >> "$T/calls"
n() { c=$(cat "$T/$1" 2>/dev/null || echo 0); echo $((c+1)) > "$T/$1"; echo "$c"; }
case "$1 $2" in
  "release view") [ "$(n view)" -lt "${VIEW_FAIL:-0}" ] && exit 1; ls "$T/rel" ;;
  "release download") [ "$(n down)" -lt "${DOWN_FAIL:-0}" ] && exit 1; cp "$T/rel/digest_state.json.gz" build/ ;;
  "release upload") f="${@: -1}"; rm -f "$T/rel/$(basename "$f")"; [ "$(n up)" -lt "${UP_FAIL:-0}" ] && { echo "HTTP 500" >&2; exit 1; }; cp "$f" "$T/rel/" ;;
  api*) echo 2027-01-01T01:31:25Z ;;
esac
'''


def step(name: str) -> str:
    """ワークフローの1手順の run をそのまま取り出す"""
    body = (ROOT / ".github/workflows/daily-digest.yml").read_text(encoding="utf-8").split(f"- name: {name}\n")[1]
    out = []
    for line in body.split("run: |\n")[1].splitlines():
        if line.strip() and not line.startswith(" " * 10):
            break
        out.append(line[10:])
    return "\n".join(out).replace("${{ github.event.inputs.rebuild }}", "").replace("${{ github.repository }}", "o/r")


def run(script: str, stored: bool, **env):
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        for d in ("bin", "rel", "work/build"):
            (t / d).mkdir(parents=True)
        for name, body in (("gh", GH), ("sleep", "#!/bin/bash\n"), ("git", "#!/bin/bash\n"),
                           ("python", '#!/bin/bash\necho "python $*" >> "$T/calls"\n')):
            (t / "bin" / name).write_text(body)
            (t / "bin" / name).chmod(0o755)
        if stored:
            (t / "rel/digest_state.json.gz").write_bytes(gzip.compress(b"old"))
        (t / "work/new.gz").write_bytes(b"new")
        p = subprocess.run(["bash", "-e", "-c", script], cwd=t / "work", capture_output=True, text=True,
                           env={"PATH": f"{t}/bin:{os.environ['PATH']}", "T": tmp, "LATEST_TAG": "data-latest", "LABEL": "x", **env})
        return p.returncode, (t / "calls").read_text(), sorted(x.name for x in (t / "rel").iterdir()), (t / "work/build/digest_state.json.gz").exists()


fetch = step("前回までの記録を取ってくる")
rc, calls, _, got = run(fetch, True)
assert rc == 0 and got and "rebuild" not in calls, "ふつうは取ってくるだけ"
rc, calls, _, got = run(fetch, True, DOWN_FAIL="2", VIEW_FAIL="1")
assert rc == 1 and "rebuild" not in calls, "取れないだけなら、初回扱いにも作り直しにもせず止まる"
rc, calls, _, got = run(fetch, True, DOWN_FAIL="2")
assert rc == 0 and got, "一時的なら取り直す"
rc, calls, _, _ = run(fetch, False)
assert rc == 0 and "digest.py rebuild --last-issue 2027-01-01T01:31:25Z" in calls, "本当に無ければ履歴から作り直す"

upload = f"bash {ROOT}/scripts/release_upload.sh data-latest new.gz"
rc, _, rel, _ = run(upload, False, UP_FAIL="1")
assert rc == 0 and rel == ["new.gz"], "消したあとの 500 でも、やり直して置く"
assert "scripts/release_upload.sh" in step("記録を Releases に置く")
print("ok")
