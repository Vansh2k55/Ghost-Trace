# PyInstaller build:  pyinstaller ghosttrace.spec --noconfirm
# Produces dist/GhostTrace/GhostTrace.exe (a folder build, which starts much
# faster than a single file for an application of this size).
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

datas = collect_data_files("rapidocr")  # configuration and ONNX models
for package in ("huggingface_hub", "tokenizers", "numpy", "tqdm", "filelock", "pyyaml"):
    datas += copy_metadata(package)

hidden = collect_submodules("rapidocr") + ["sqlcipher3", "win32crypt"]

analysis = Analysis(
    ["main.py"],
    pathex=["."],
    datas=datas,
    hiddenimports=hidden,
    # PyTorch and friends may still be installed in an older environment.
    excludes=["tkinter", "matplotlib", "pytest", "benchmarks", "tests", "IPython", "torch",
              "transformers", "sentence_transformers", "sklearn", "scipy", "sympy"],
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    exclude_binaries=True,
    name="GhostTrace",
    console=False,
    upx=False,
)
collect = COLLECT(exe, analysis.binaries, analysis.datas, upx=False, name="GhostTrace")
