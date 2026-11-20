"""Install pinned English–Russian model archives for local inference."""

import hashlib
import sys
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

REPOSITORY = "https://raw.githubusercontent.com/LibreTranslate/LibreTranslate-Models/3d5ca0a2c3c302287339b2944329f767ac1673f4"
OPUS = "opus-mt-en-ru-ctranslate2-int8"
MODELS = {
    "en_ru": (
        f"https://huggingface.co/ordois/{OPUS}/resolve/main/{OPUS}.zip",
        "f4c3ab9becb25549673ae407c5db73f86bcf57719426e497c592415a5b512bcd",
        OPUS, ("model.bin", "config.json", "source.spm", "target.spm", "shared_vocabulary.json"),
    ),
    "ru_en": (
        f"{REPOSITORY}/ru_en.argosmodel",
        "cfda9fc0b2164a525a9db96d8bfd8f20c15c366fef971462ac5abb29f3feba45",
        "ru_en", ("metadata.json", "sentencepiece.model", "model/model.bin", "model/shared_vocabulary.txt"),
    ),
}


def install(destination):
    with TemporaryDirectory() as temp:
        for language, (url, expected, root, files) in MODELS.items():
            archive = Path(temp) / f"{language}.zip"
            with urlopen(url, timeout=45) as source, archive.open("wb") as output:
                copyfileobj(source, output)
            with archive.open("rb") as downloaded:
                if hashlib.file_digest(downloaded, "sha256").hexdigest() != expected:
                    raise RuntimeError(f"Checksum mismatch for {language} translation model")
            with ZipFile(archive) as source:
                for name in files:
                    member = f"{root}/{name}"
                    target = destination / language / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with source.open(member) as file, target.open("wb") as output:
                        copyfileobj(file, output)


if __name__ == "__main__":
    install(Path(sys.argv[1] if len(sys.argv) > 1 else "models"))
