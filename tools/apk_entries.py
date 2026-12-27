import sys, zipfile

z = zipfile.ZipFile(sys.argv[1])
filt = sys.argv[2] if len(sys.argv) > 2 else ""
for n in z.namelist():
    if filt and filt not in n:
        continue
    print(f"{z.getinfo(n).file_size:9d}  {n}")
