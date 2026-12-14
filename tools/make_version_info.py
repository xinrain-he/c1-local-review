"""Generate the Windows version resource for the current version."""
import io
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
text = open(os.path.join(ROOT, "version.py"), encoding="utf-8").read()
version = re.search(r'__version__\s*=\s*"([^"]+)"', text).group(1)
major, minor, patch = (version.split(".") + ["0", "0"])[:3]

template = """VSVersionInfo(
  ffi=FixedFileInfo(filevers=({m},{n},{p},0), prodvers=({m},{n},{p},0), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0,0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'C1 Local Review'),
      StringStruct('FileDescription', 'Capture One local review server'),
      StringStruct('FileVersion', '{v}'),
      StringStruct('InternalName', 'C1LocalReview'),
      StringStruct('OriginalFilename', 'C1LocalReview-v{v}.exe'),
      StringStruct('ProductName', 'C1 Local Review'),
      StringStruct('ProductVersion', '{v}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""".format(m=major, n=minor, p=patch, v=version)

out = os.path.join(ROOT, "build", "version_info.txt")
os.makedirs(os.path.dirname(out), exist_ok=True)
with io.open(out, "w", encoding="ascii", newline="\n") as f:
    f.write(template)
print("wrote", out, "for", version)
