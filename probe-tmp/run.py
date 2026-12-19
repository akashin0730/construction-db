import subprocess, re, urllib.request
for t in ["0003119771", "0003126275", "0003126242", "0003458439", "0003114535"]:
    subprocess.run(["python", "scripts/estat.py", "meta", t])
subprocess.run(["python", "scripts/estat.py", "search", "建設労働需給", "--limit", "10"])
b = urllib.request.urlopen(urllib.request.Request("https://www.mlit.go.jp/toukeijouhou/chojou/labor.htm", headers={"User-Agent": "Mozilla/5.0"}), timeout=30).read().decode("utf-8", "replace")
for m in re.findall(r'href="([^"]+\.(?:xlsx?|csv|pdf))"', b)[:40]:
    print("LINK", m)
