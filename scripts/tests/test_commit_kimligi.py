"""İş akışları commit'leri yalnızca hattın bot kimliğiyle atar.

Neden (2 Ocak 2027): geçmiş yeniden yazılıp yazarlar iki kimlikte toplandı (repo sahibi ve
ononoki-dp[bot]; AGENTS.md §1). Önceden book-pr-sync github-actions[bot], restore-branch
eptran-restore adıyla commit atıyordu; kitap PR'ıyla main'e giren bu commit'ler katkıcı listesinde
ayrı ad olarak görünüyordu. Yeni bir iş akışı başka bir ad yazarsa bu test kırılır.
"""
import glob
import os
import re
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
WORKFLOWS = os.path.join(ROOT, ".github", "workflows")

SLUG = "${{ steps.app-token.outputs.app-slug }}[bot]"
ALLOWED = {
    "name": {SLUG, "ononoki-dp[bot]"},
    "email": {SLUG + "@users.noreply.github.com", "ononoki-dp[bot]@users.noreply.github.com"},
}

# git config [--global] user.name "X" | git -C dir config user.email "X" | git -c user.name="X"
CONFIG_RE = re.compile(r"""\bconfig\s+(?:--global\s+)?user\.(name|email)\s+["']([^"']+)["']""")
INLINE_RE = re.compile(r"""-c\s+user\.(name|email)=(?:"([^"]+)"|'([^']+)'|(\S+))""")
# env: bloğunda (GIT_AUTHOR_NAME: ${{ ... }}[bot]) değer satır sonuna kadar sürer, boşluk içerebilir.
ENV_RE = re.compile(r"""\bGIT_(?:AUTHOR|COMMITTER)_(NAME|EMAIL)\s*[:=]\s*(.+?)\s*$""", re.M)


def identities(text):
    """İş akışı metnindeki (alan, değer) kimlik ayarları."""
    found = [(k, v) for k, v in CONFIG_RE.findall(text)]
    found += [(k, a or b or c) for k, a, b, c in INLINE_RE.findall(text)]
    found += [(k.lower(), v.strip("\"'")) for k, v in ENV_RE.findall(text)]
    return found


class CommitKimligiTest(unittest.TestCase):
    def test_ayristirici_bilinen_bicimleri_yakalar(self):
        text = (
            'git config user.name "github-actions[bot]"\n'
            'git -C source config user.email "x@eptran.local"\n'
            'git config --global user.name "${{ steps.app-token.outputs.app-slug }}[bot]"\n'
            'git -c user.name="eptran-restore" -c user.email="restore@users.noreply.github.com" commit\n'
            'GIT_AUTHOR_NAME: eptran-bot\n'
            '  GIT_COMMITTER_EMAIL: ${{ steps.app-token.outputs.app-slug }}[bot]@users.noreply.github.com\n'
        )
        self.assertEqual(identities(text), [
            ("name", "github-actions[bot]"),
            ("email", "x@eptran.local"),
            ("name", SLUG),
            ("name", "eptran-restore"),
            ("email", "restore@users.noreply.github.com"),
            ("name", "eptran-bot"),
            ("email", SLUG + "@users.noreply.github.com"),
        ])

    def test_is_akislari_yalnizca_bot_kimligini_kullanir(self):
        files = sorted(glob.glob(os.path.join(WORKFLOWS, "*.yml")))
        self.assertTrue(files)
        seen = 0
        for path in files:
            with open(path, encoding="utf-8") as f:
                text = f.read()
            for field, value in identities(text):
                seen += 1
                with self.subTest(dosya=os.path.basename(path), alan=field):
                    self.assertIn(value, ALLOWED[field],
                                  f"{os.path.basename(path)}: user.{field}={value!r}; hattın commit'leri "
                                  f"ononoki-dp[bot] kimliğiyle atılır (AGENTS.md §1)")
        # Ayrıştırıcı bir gün hiçbir şey bulamaz hâle gelirse test boşuna geçmesin.
        self.assertGreater(seen, 20)


if __name__ == "__main__":
    unittest.main()
