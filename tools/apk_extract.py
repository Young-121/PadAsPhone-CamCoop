import sys, os, zipfile

apk, out, *pats = sys.argv[1:]
os.makedirs(out, exist_ok=True)
z = zipfile.ZipFile(apk)
n_ok = 0
for name in z.namelist():
    if any(p in name for p in pats):
        dst = os.path.join(out, name.replace("/", "_"))
        with open(dst, "wb") as f:
            f.write(z.read(name))
        print(f"{z.getinfo(name).file_size:9d}  {name}  ->  {dst}")
        n_ok += 1
print(f"extracted {n_ok}")
