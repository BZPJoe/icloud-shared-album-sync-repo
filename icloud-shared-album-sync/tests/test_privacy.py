"""Keep usable album links and personal hostnames out of source and examples."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALBUM_LINK = re.compile(
    r"https?://(?:www\.)?icloud\.com/sharedalbum/?#[\w-]+"
    r"|https?://photos\.icloud\.com(?:\.cn)?/shared/(?:album|gallery)/[\w-]+",
    re.IGNORECASE,
)
ALLOWED_IDS = {"YOUR_PUBLIC_ALBUM_ID", "SYNTHETIC_PUBLIC_ALBUM_ID"}
ALBUM_ID = re.compile(r"[\w-]+$")
# Only official service endpoints, project links, and reserved example hosts
# are expected in repository source. Dynamic URL expressions are not literal hosts.
URL_HOST = re.compile(r"https?://([a-zA-Z0-9.-]+)(?=[:/\s\"'<>\x60]|$)")
TEXT_SUFFIXES = {".md", ".txt", ".py", ".yaml", ".yml", ".sh", ".json", ".toml"}


class PrivacyTests(unittest.TestCase):
    def test_no_live_album_links_or_personal_domains(self):
        violations = []
        for file in ROOT.rglob("*"):
            relative = file.relative_to(ROOT)
            if any(part in {".git", ".codex", "__pycache__", ".venv"} for part in relative.parts):
                continue
            if not file.is_file() or (file.suffix.lower() not in TEXT_SUFFIXES and file.name != "Dockerfile"):
                continue
            content = file.read_text(encoding="utf-8")
            for n, line in enumerate(content.splitlines(), 1):
                if any(ALBUM_ID.search(match.group()).group() not in ALLOWED_IDS
                       for match in ALBUM_LINK.finditer(line)):
                    violations.append(f"{relative}:{n}: non-placeholder album ID")
                for match in URL_HOST.finditer(line):
                    host = match.group(1).lower()
                    allowed = (host in {"github.com", "raw.githubusercontent.com", "ghcr.io", "example.test"}
                               or host == "icloud.com" or host.endswith(".icloud.com")
                               or host == "icloud.com.cn" or host.endswith(".icloud.com.cn"))
                    if not allowed:
                        violations.append(f"{relative}:{n}: unexpected URL host")
        # Never include an actual URL or ID in CI failure output.
        self.assertEqual(violations, [], "\n".join(violations))


if __name__ == "__main__":
    unittest.main()
