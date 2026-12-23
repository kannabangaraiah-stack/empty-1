"""python -m captioner.download_model <model> <folder>"""
import sys

from . import config  # noqa: F401  (sets download options first)

if __name__ == "__main__":
    from faster_whisper.utils import download_model
    download_model(sys.argv[1], output_dir=sys.argv[2])
