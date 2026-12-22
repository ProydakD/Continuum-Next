"""Вывести полный JSON-протокол M в stdout без сохранения профиля."""
import sys

from . import run
from .adapter import encode


if __name__ == "__main__":
    sys.stdout.buffer.write((encode(run()) + "\n").encode())
