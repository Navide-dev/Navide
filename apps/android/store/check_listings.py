"""Checks the store listings against Google Play's limits and prints the counts.

Run: python3 apps/android/store/check_listings.py
Counts Unicode code points of each file without its final newline.
"""
import pathlib
import sys

LIMITS = {"title.txt": 30, "short_description.txt": 80, "full_description.txt": 4000}
LOCALES = ["en-US", "zh-TW", "zh-CN", "ja-JP", "ko-KR", "de-DE", "es-ES", "fr-FR", "pt-BR", "ru-RU", "vi"]

root = pathlib.Path(__file__).resolve().parent / "listings"
failed = False
print(f"{'locale':8} {'title':>5} {'short':>5} {'full':>5}")
for locale in LOCALES:
    counts = []
    for name, limit in LIMITS.items():
        path = root / locale / name
        if not path.is_file():
            print(f"{locale}: missing {name}")
            failed = True
            counts.append(-1)
            continue
        text = path.read_text(encoding="utf-8").removesuffix("\n")
        if not text.strip():
            print(f"{locale}: {name} is empty")
            failed = True
        if len(text) > limit:
            print(f"{locale}: {name} has {len(text)} characters, limit {limit}")
            failed = True
        counts.append(len(text))
    print(f"{locale:8} {counts[0]:>5} {counts[1]:>5} {counts[2]:>5}")
sys.exit(1 if failed else 0)
