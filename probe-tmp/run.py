import subprocess
for w in ["住宅着工 月次 利用関係別", "建築着工 使途別 月次", "建設工事受注動態統計", "建設労働需給調査", "建設総合統計"]:
    subprocess.run(["python", "scripts/estat.py", "search", w, "--limit", "25"])
