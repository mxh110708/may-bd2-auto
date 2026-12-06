"""Build i18n/en_US/LC_MESSAGES/ok.po + ok.mo from the workbooks in this folder.

Game words come from souseha BD2DB (names.json, terms.md). Needs polib.
"""

import json
import os
import re
import subprocess
import sys

import polib

SP = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(SP, "..", ".."))
names = json.load(open(f"{SP}/names.json", encoding="utf-8"))
ui_keys = json.load(open(f"{SP}/ui_keys.json", encoding="utf-8"))
extra = json.load(open(f"{SP}/extra.json", encoding="utf-8"))


def placeholders(s):
    return sorted(re.findall(r"\{[a-z]+\}", s))


def write(lang, entries, merge_existing=False):
    folder = f"{REPO}/i18n/{lang}/LC_MESSAGES"
    os.makedirs(folder, exist_ok=True)
    path = f"{folder}/ok.po"
    if merge_existing and os.path.exists(path):
        po = polib.pofile(path)
    else:
        po = polib.POFile()
        po.metadata = {
            "Project-Id-Version": "ok-bd2 1.0",
            "Language": lang,
            "MIME-Version": "1.0",
            "Content-Type": "text/plain; charset=UTF-8",
            "Content-Transfer-Encoding": "8bit",
        }
    existing = {e.msgid: e for e in po}
    for msgid, msgstr in sorted(entries.items()):
        if not msgstr:
            continue
        assert placeholders(msgid) == placeholders(msgstr), (lang, msgid, msgstr)
        if msgid in existing:
            existing[msgid].msgstr = msgstr
        else:
            po.append(polib.POEntry(msgid=msgid, msgstr=msgstr))
    po.wrapwidth = 999999
    po.save(path)
    subprocess.run(
        [sys.executable, f"{REPO}/scripts/compile_translations.py", path, f"{folder}/ok.mo"],
        check=True,
    )
    print(lang, len(po))


book = json.load(open(f"{SP}/ui_en.json", encoding="utf-8"))["translations"]
missing = [k for k in ui_keys if k not in book]
assert not missing, ("en", missing[:5])
entries = {k: book[k] for k in ui_keys}
for cn, d in names.items():
    if d.get("en"):
        entries[cn] = d["en"]
for zh, d in extra.items():
    if d.get("en"):
        entries[zh] = d["en"]
write("en_US", entries, merge_existing=True)
