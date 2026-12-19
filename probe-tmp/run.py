import subprocess, json
subprocess.run(["python", "scripts/theme_stats.py", "build"])
d = json.load(open("public/data/theme_stats.json"))
for k, s in d["series"].items():
    print("SER", k, s["latest"], s["updated"], [(l["label"], l["last"], round(l["yoy"] or 0, 3)) for l in s["lines"]])
