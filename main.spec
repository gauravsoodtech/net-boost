# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[('resources', 'resources')],
    # NumPy 2.4 imports some of its own modules from C code, which PyInstaller
    # 6.11 can't see: without this the exe crashed on numpy._core._exceptions.
    hiddenimports=collect_submodules('numpy._core', filter=lambda name: '.tests' not in name),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # Optional extras NetBoost never uses: pyqtgraph's flowchart pulls SciPy,
    # SciPy pulls pytest, pytest pulls Pygments and Pillow, pkg_resources pulls
    # pywin32. Leaving them in made the exe about twice as big.
    excludes=['scipy', 'PIL', 'pytest', '_pytest', 'py', 'pygments',
              'win32com', 'pythoncom', 'pywintypes', 'pywin', 'win32ui'],
    noarchive=False,
    optimize=0,
)
# Qt's OpenGL and Qt Quick files. NetBoost draws plain widgets, no OpenGL.
_UNUSED_QT = ('opengl32sw', 'd3dcompiler', 'libegl', 'libglesv2', 'qt5quick', 'qt5qml', 'qwebgl')
a.binaries = [b for b in a.binaries if not any(name in b[0].lower() for name in _UNUSED_QT)]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='NetBoost',
    icon='resources/netboost.ico',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=True,
)
