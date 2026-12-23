# けんせつ朝礼ラジオ（試作）
建設業DBのデータから、2匹のキャラクターが話す5〜10分の動画を作る。

1. `scripts/日付.json` に台本を書く（`["だれ", "せりふ", 黒板を何行目まで出すか]`）。元ネタは各社の発表・官公庁・入札結果などの一次情報だけを使い、業界紙の記事は使わない。
2. フォント（M PLUS Rounded 1c の Bold / ExtraBold、Klee One SemiBold。どれも OFL）を `fonts/` に置く。
3. VOICEVOX エンジンを起動する: `docker run --rm -p 50021:50021 voicevox/voicevox_engine:cpu-latest`
4. `python radio/build.py radio/scripts/2026-12-23.json`（読みの点検だけなら `--readings`）。ffmpeg・node の playwright・numpy・pillow が要る。

出力は `out/日付/`（`video.mp4`・概要欄の `description.txt`・読みの一覧 `readings.txt`）。読み間違いは `readings.json` に足す。
