"""Import catalogs and capture the upstream assistant revision without checking it out."""

import argparse
import ast
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "src/cutmanager/assets"


def normalize(text):
    return " ".join(text.replace("’", "'").replace("…", "...").replace("：", ":")
                    .replace("&", "").casefold().split())


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("upstream", type=Path)
    cli.add_argument("--ref", default="origin/main")
    opts = cli.parse_args()

    def git(*args):
        return subprocess.check_output(["git", "-C", str(opts.upstream), *args]).decode("utf-8")

    revision = git("rev-parse", "--verify", opts.ref + "^{commit}").strip()

    def read(path):
        return git("show", revision + ":" + path)

    languages = re.findall(r'\{"([a-z_]+(?:CN)?)","([^"]+)"\}', read("src/language_options.h").split("systemLanguage")[0])
    if not {"it", "en"} <= dict(languages).keys():
        raise ValueError("Il catalogo delle lingue DevStudio non ha il formato atteso.")
    legacy = json.loads(read("resources/i18n/legacy.json"))
    catalog = json.loads(read("resources/i18n/catalog.json"))
    strings = set()
    for path in (ROOT / "src/cutmanager").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                text = normalize(node.value)
                if 1 <= len(text) <= 300:
                    strings.add(text)

    def put(row, source, value):
        key = normalize(source)
        if key in strings and value.strip():
            row[key] = value

    translations = {}
    for language, _ in languages:
        row = {}
        for record in legacy.get(language, legacy.get("en", [])):
            if len(record) >= 3 and all(isinstance(x, str) for x in record[:3]):
                put(row, record[0], record[2])
                put(row, record[1], record[2])
        for source, values in catalog.items():
            value = source if language == "it" else values.get(language) or values.get("en") or source
            for key in (source, *values.values()):
                put(row, key, value)
        translations[language] = row

    header = read("src/assistant_settings.h")
    endpoint = re.search(r'defaultServiceUrl\s*=\s*"([^"]+)"', header).group(1)
    if not re.fullmatch(r"https://(?:www\.)?devstudio\.it/chatphp/assistente\.php", endpoint):
        raise ValueError("L'indirizzo DevStudio è cambiato. Verifica il contratto HTTPS prima di importarlo.")
    contract_paths = ["src/assistant_client.cpp", "src/assistant_settings.cpp", "src/assistant.cpp",
                      "src/assistant_robot.cpp", "resources/assistant/system-prompt.md",
                      "tools/assistant/proxy/assistente.php", "tools/assistant/proxy/segnalazioni.php"]
    fingerprints = {p: git("rev-parse", revision + ":" + p).strip() for p in contract_paths}
    target = ASSETS / "locales/devstudio.json"
    previous = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
    for path, fingerprint in fingerprints.items():
        old = previous.get("assistant_files", {}).get(path)
        if old is not None and old != fingerprint:
            print("Da confrontare con l'adattamento CutManager:", path)
    result = {"revision": revision, "languages": languages, "service": endpoint,
              "assistant_files": fingerprints, "catalog": translations}
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"DevStudio {revision[:12]}: {len(languages)} lingue, {len(translations['en'])} etichette condivise.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
