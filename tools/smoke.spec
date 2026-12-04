# -*- mode: python ; coding: utf-8 -*-
# Frozen smoke test for the NetBoost.exe build. Unit tests can't catch a bundle
# that is missing a module, so run this after changing main.spec or upgrading
# packages (from the repo folder):
#
#   pyinstaller tools/smoke.spec --noconfirm --distpath build/smoke-dist --workpath build/smoke-work
#   build\smoke-dist\smoke.exe          (prints "SMOKE OK ...")
#
# It runs main.spec itself with only these swapped: entry script (smoke.py),
# name, console on, no admin manifest, and absolute paths for the repo files.
import os

REPO = os.path.dirname(SPECPATH)
with open(os.path.join(REPO, "main.spec"), encoding="utf-8") as f:
    text = f.read()
swaps = {
    "['main.py']": repr([os.path.join(SPECPATH, "smoke.py")]),
    "pathex=[]": f"pathex=[{REPO!r}]",
    "('resources', 'resources')": repr((os.path.join(REPO, "resources"), "resources")),
    "icon='resources/netboost.ico'": f"icon={os.path.join(REPO, 'resources', 'netboost.ico')!r}",
    "name='NetBoost'": "name='smoke'",
    "console=False": "console=True",
    "uac_admin=True": "uac_admin=False",
}
for old, new in swaps.items():
    assert text.count(old) == 1, f"main.spec changed: {old!r} not found once"
    text = text.replace(old, new)
exec(text)
