import os
import unittest
from unittest import mock

from helpers import ProjectCase

from social_uploader import config
from social_uploader.config import ConfigError


class DotenvTest(ProjectCase):
    def test_parsing(self):
        p = self.root / "x.env"
        p.write_text('# c\nexport A=1\nB="two words"\nC=three # comment\nD=\'x#y\'\n\nE=\n', encoding="utf-8")
        self.assertEqual(config.parse_dotenv(p), {"A": "1", "B": "two words", "C": "three", "D": "x#y", "E": ""})

    def test_bad_line(self):
        p = self.root / "x.env"
        p.write_text("JUSTTEXT\n", encoding="utf-8")
        with self.assertRaises(ConfigError):
            config.parse_dotenv(p)

    def test_environment_wins_over_dotenv(self):
        with mock.patch.dict(os.environ, {"UPLOADER_MEDIA_ROOT": str(self.root / "elsewhere")}):
            s = config.load_settings(root=self.root)
        self.assertEqual(s.media_root, self.root / "elsewhere")

    def test_relative_paths_resolve_against_root(self):
        self.assertEqual(self.settings.media_root, self.root / "media")
        self.assertEqual(self.settings.youtube_client_secret, self.root / "secrets" / "youtube" / "client_secret.json")
        self.assertEqual(self.settings.graph_facebook_url, "https://graph.facebook.com/v27.0")


class AccountsTest(ProjectCase):
    def test_resolve_targets(self):
        s = self.settings
        self.assertEqual(s.resolve("youtube").key, "youtube:cooking")          # default
        self.assertEqual(s.resolve("instagram:cooking").key, "instagram:cooking")
        self.assertEqual(s.resolve("instagram:@TRAVEL_IG").key, "instagram:travel")  # by username
        self.assertEqual(s.resolve("youtube:second").label, "Second")

    def test_unknown_account_lists_configured(self):
        with self.assertRaises(ConfigError) as e:
            self.settings.resolve("instagram:nobody")
        self.assertIn("travel", str(e.exception))

    def test_unknown_platform(self):
        with self.assertRaises(ConfigError):
            self.settings.resolve("tiktok:x")

    def test_youtube_token_file_default(self):
        s = self.settings
        self.assertEqual(s.youtube_token_file(s.resolve("youtube:second")),
                         self.root / "secrets" / "youtube" / "second.token.json")

    def test_secret_missing(self):
        with self.assertRaises(ConfigError) as e:
            self.settings.secret("NOPE_TOKEN")
        self.assertIn(".env", str(e.exception))

    def _load(self, toml):
        (self.root / "config" / "accounts.toml").write_text(toml, encoding="utf-8")
        return config.load_settings(root=self.root)

    def test_validation(self):
        for bad in ('[instagram.x]\nusername = "a"\n',                     # no token_env
                    '[youtube."Bad Name"]\n',                               # invalid name
                    '[defaults]\nyoutube = "ghost"\n[youtube.cooking]\n',     # default not configured
                    '[youtube\n'):                                          # TOML syntax
            with self.assertRaises(ConfigError, msg=bad):
                self._load(bad)

    def test_disabled_accounts_hidden(self):
        s = self._load('[youtube.a]\n[youtube.b]\nenabled = false\n')
        self.assertEqual([a.key for a in s.all_accounts()], ["youtube:a"])
        self.assertEqual(s.resolve("youtube").key, "youtube:a")  # single account = implicit default

    def test_several_accounts_without_default(self):
        s = self._load('[youtube.a]\n[youtube.b]\n')
        with self.assertRaises(ConfigError):
            s.resolve("youtube")


if __name__ == "__main__":
    unittest.main()
