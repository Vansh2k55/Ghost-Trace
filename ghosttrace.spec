# PyInstaller build:  pyinstaller ghosttrace.spec --noconfirm
# Produces dist/GhostTrace/GhostTrace.exe (a folder build, which starts much
# faster than a single file for an application of this size).
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

datas = collect_data_files("rapidocr")  # configuration and ONNX models
for package in ("sentence-transformers", "transformers", "huggingface_hub", "torch",
                "tokenizers", "safetensors", "numpy", "tqdm", "regex", "requests",
                "packaging", "filelock", "pyyaml"):
    datas += copy_metadata(package)

hidden = collect_submodules("rapidocr") + collect_submodules("sentence_transformers")
hidden += ["transformers.models.bert", "transformers.models.bert.modeling_bert",
           "transformers.models.bert.tokenization_bert"]

analysis = Analysis(
    ["main.py"],
    pathex=["."],
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "pytest", "benchmarks", "tests", "IPython"],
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
