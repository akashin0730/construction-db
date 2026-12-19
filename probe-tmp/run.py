import subprocess
subprocess.run(["python", "scripts/estat.py", "search", "住宅着工統計", "--year", "2026", "--limit", "40"])
subprocess.run(["python", "scripts/estat.py", "search", "新設住宅着工 月次", "--year", "2025", "--limit", "20"])
subprocess.run(["python", "scripts/estat.py", "search", "建築着工統計", "--code", "00600120", "--limit", "60"])
