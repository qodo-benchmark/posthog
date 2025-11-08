import json
from datetime import datetime
from pathlib import Path
from typing import Any

from posthog.test.base import BaseTest

from django.core.management import call_command

from posthog.models import Organization, Team, User
from posthog.models.file_system.file_system_shortcut import FileSystemShortcut
from posthog.models.user_home_settings import UserHomeSettings


class TestRestoreUserSettingsCommand(BaseTest):
    def setUp(self):
        super().setUp()
        self.backup_dir = Path(".posthog-backups-test")
        self.backup_dir.mkdir(exist_ok=True)

        # Set up initial user state
        self.user.theme_mode = "light"
        self.user.toolbar_mode = "toolbar"
        self.user.anonymize_data = False
        self.user.hedgehog_config = None
        self.user.save()

    def tearDown(self):
        super().tearDown()
        # Clean up test backups
        if self.backup_dir.exists():
            for file in self.backup_dir.glob("*.json"):
                file.unlink()
            self.backup_dir.rmdir()

    def _create_backup_file(
        self,
        user_id,
        team_id,
        user_email="test@posthog.com",
        team_name="Test Team",
        include_preferences=True,
        include_home_settings=True,
        include_shortcuts=True,
    ):
        """Helper to create a test backup file"""
        backup_data: dict[str, Any] = {
            "metadata": {
                "backed_up_at": datetime.now().isoformat(),
                "user_id": user_id,
                "user_email": user_email,
                "team_id": team_id,
                "team_name": team_name,
                "settings_included": [],
            }
        }

        if include_preferences:
            backup_data["metadata"]["settings_included"].append("user_preferences")
            backup_data["user_preferences"] = {
                "theme_mode": "dark",
                "toolbar_mode": "disabled",
                "anonymize_data": True,
                "hedgehog_config": {"test": "value"},
                "events_column_config": {"active": "BACKUP"},
                "has_seen_product_intro_for": {"test": True},
                "partial_notification_settings": {"plugin_disabled": True},
                "email_opt_in": True,
            }

        if include_home_settings:
            backup_data["metadata"]["settings_included"].append("home_settings")
            backup_data["home_settings"] = {
                "tabs": [{"id": "backup_tab", "pathname": "/backup"}],
                "homepage": {"id": "backup_home", "pathname": "/backup/home"},
                "updated_at": datetime.now().isoformat(),
            }

        if include_shortcuts:
            backup_data["metadata"]["settings_included"].append("shortcuts")
            backup_data["shortcuts"] = [
                {
                    "path": "backup/path1",
                    "type": "insight",
                    "ref": "ref1",
                    "href": "/backup1",
                    "created_at": datetime.now().isoformat(),
                },
                {
                    "path": "backup/path2",
                    "type": "dashboard",
                    "ref": "ref2",
                    "href": "/backup2",
                    "created_at": datetime.now().isoformat(),
                },
            ]

        filename = f"backup_user{user_id}_team{team_id}_test.json"
        filepath = self.backup_dir / filename

        with open(filepath, "w") as f:
            json.dump(backup_data, f)

        return filepath

    def test_restore_all_settings(self):
        """Test restoring all settings from a backup"""
        backup_file = self._create_backup_file(self.user.id, self.team.id)

        call_command("restore_user_settings", str(backup_file))

        # Verify user preferences were restored
        self.user.refresh_from_db()
        assert self.user.theme_mode == "dark"
        assert self.user.toolbar_mode == "disabled"
        assert self.user.anonymize_data is True
        assert self.user.hedgehog_config == {"test": "value"}
        assert self.user.email_opt_in is True

        # Verify home settings were restored
        home_settings = UserHomeSettings.objects.get(user=self.user, team=self.team)
        assert len(home_settings.tabs) == 1
        assert home_settings.tabs[0]["id"] == "backup_tab"
        assert home_settings.homepage is not None
        assert home_settings.homepage["id"] == "backup_home"

        # Verify shortcuts were restored
        shortcuts = FileSystemShortcut.objects.filter(user=self.user, team=self.team)
        assert shortcuts.count() == 2
        paths = {s.path for s in shortcuts}
        assert paths == {"backup/path1", "backup/path2"}

    def test_restore_dry_run(self):
        """Test that dry-run mode doesn't actually change anything"""
        backup_file = self._create_backup_file(self.user.id, self.team.id)

        # Store original values
        original_theme = self.user.theme_mode
        original_toolbar = self.user.toolbar_mode

        call_command("restore_user_settings", str(backup_file), dry_run=True)

        # Verify nothing changed
        self.user.refresh_from_db()
        assert self.user.theme_mode == original_theme
        assert self.user.toolbar_mode == original_toolbar

        # Verify no home settings or shortcuts were created
        assert not UserHomeSettings.objects.filter(user=self.user, team=self.team).exists()
        assert FileSystemShortcut.objects.filter(user=self.user, team=self.team).count() == 0

    def test_restore_specific_category(self):
        """Test restoring only specific categories"""
        backup_file = self._create_backup_file(self.user.id, self.team.id)

        # Restore only shortcuts
        call_command("restore_user_settings", str(backup_file), categories=["shortcuts"])

        # Verify only shortcuts were restored
        assert FileSystemShortcut.objects.filter(user=self.user, team=self.team).count() == 2

        # User preferences should not be changed
        self.user.refresh_from_db()
        assert self.user.theme_mode == "light"  # Original value

        # Home settings should not be created
        assert not UserHomeSettings.objects.filter(user=self.user, team=self.team).exists()

    def test_restore_to_different_user(self):
        """Test restoring to a different user"""
        backup_file = self._create_backup_file(self.user.id, self.team.id)

        # Create another user
        user2 = User.objects.create(email="user2@posthog.com")

        call_command("restore_user_settings", str(backup_file), target_user_id=user2.id)

        # Verify settings were restored to user2
        user2.refresh_from_db()
        assert user2.theme_mode == "dark"
        assert user2.toolbar_mode == "disabled"

        # Original user should be unchanged
        self.user.refresh_from_db()
        assert self.user.theme_mode == "light"

    def test_restore_to_different_team(self):
        """Test restoring to a different team"""
        backup_file = self._create_backup_file(self.user.id, self.team.id)

        # Create another team
        org2 = Organization.objects.create(name="Org 2")
        team2 = Team.objects.create(organization=org2, name="Team 2")

        call_command("restore_user_settings", str(backup_file), target_team_id=team2.id)

        # Verify home settings were restored to team2
        home_settings = UserHomeSettings.objects.get(user=self.user, team=team2)
        assert home_settings.tabs[0]["id"] == "backup_tab"

        # Verify shortcuts were restored to team2
        shortcuts = FileSystemShortcut.objects.filter(user=self.user, team=team2)
        assert shortcuts.count() == 2

        # Original team should have no settings
        assert not UserHomeSettings.objects.filter(user=self.user, team=self.team).exists()
        assert FileSystemShortcut.objects.filter(user=self.user, team=self.team).count() == 0

    def test_restore_merges_shortcuts_by_default(self):
        """Test that restore merges shortcuts by default (doesn't delete existing)"""
        # Create existing shortcuts
        FileSystemShortcut.objects.create(user=self.user, team=self.team, path="existing/path", type="insight")

        backup_file = self._create_backup_file(self.user.id, self.team.id)

        call_command("restore_user_settings", str(backup_file))

        # Should have both existing and restored shortcuts
        shortcuts = FileSystemShortcut.objects.filter(user=self.user, team=self.team)
        assert shortcuts.count() == 3
        paths = {s.path for s in shortcuts}
        assert "existing/path" in paths
        assert "backup/path1" in paths
        assert "backup/path2" in paths

    def test_restore_overwrites_shortcuts_when_flag_set(self):
        """Test that restore can overwrite existing shortcuts"""
        # Create existing shortcuts
        FileSystemShortcut.objects.create(user=self.user, team=self.team, path="existing/path", type="insight")

        backup_file = self._create_backup_file(self.user.id, self.team.id)

        call_command("restore_user_settings", str(backup_file), overwrite_shortcuts=True)

        # Should only have restored shortcuts
        shortcuts = FileSystemShortcut.objects.filter(user=self.user, team=self.team)
        assert shortcuts.count() == 2
        paths = {s.path for s in shortcuts}
        assert "existing/path" not in paths
        assert "backup/path1" in paths
        assert "backup/path2" in paths

    def test_restore_skips_duplicate_shortcuts(self):
        """Test that restore skips shortcuts that already exist"""
        # Create a shortcut with same path and type
        FileSystemShortcut.objects.create(user=self.user, team=self.team, path="backup/path1", type="insight")

        backup_file = self._create_backup_file(self.user.id, self.team.id)

        call_command("restore_user_settings", str(backup_file))

        # Should have 2 total (1 existing + 1 new from backup, 1 skipped duplicate)
        shortcuts = FileSystemShortcut.objects.filter(user=self.user, team=self.team)
        assert shortcuts.count() == 2

    def test_restore_updates_existing_home_settings(self):
        """Test that restore updates existing home settings instead of creating duplicates"""
        # Create existing home settings
        existing_home = UserHomeSettings.objects.create(
            user=self.user, team=self.team, tabs=[{"id": "existing"}], homepage={"id": "existing_home"}
        )

        backup_file = self._create_backup_file(self.user.id, self.team.id)

        call_command("restore_user_settings", str(backup_file))

        # Should still have only one home settings record
        assert UserHomeSettings.objects.filter(user=self.user, team=self.team).count() == 1

        # Verify it was updated
        existing_home.refresh_from_db()
        assert existing_home.tabs[0]["id"] == "backup_tab"
        assert existing_home.homepage is not None
        assert existing_home.homepage["id"] == "backup_home"

    def test_restore_nonexistent_backup_file(self):
        """Test restoring from a non-existent backup file"""
        call_command("restore_user_settings", "nonexistent_backup.json", backup_dir=str(self.backup_dir))

        # Should not raise an error, just exit gracefully
        # Verify nothing was changed
        self.user.refresh_from_db()
        assert self.user.theme_mode == "light"

    def test_restore_invalid_json(self):
        """Test restoring from a file with invalid JSON"""
        filepath = self.backup_dir / "invalid.json"
        with open(filepath, "w") as f:
            f.write("{ invalid json ]")

        call_command("restore_user_settings", str(filepath))

        # Should handle gracefully without raising an error
        self.user.refresh_from_db()
        assert self.user.theme_mode == "light"

    def test_restore_backup_without_metadata(self):
        """Test restoring from a backup without proper metadata"""
        filepath = self.backup_dir / "no_metadata.json"
        with open(filepath, "w") as f:
            json.dump({"user_preferences": {"theme_mode": "dark"}}, f)

        call_command("restore_user_settings", str(filepath))

        # Should handle gracefully
        self.user.refresh_from_db()
        assert self.user.theme_mode == "light"

    def test_restore_to_nonexistent_user(self):
        """Test restoring to a non-existent user ID"""
        backup_file = self._create_backup_file(self.user.id, self.team.id)

        call_command("restore_user_settings", str(backup_file), target_user_id=99999)

        # Should exit gracefully without restoring anything
        self.user.refresh_from_db()
        assert self.user.theme_mode == "light"

    def test_restore_to_nonexistent_team(self):
        """Test restoring to a non-existent team ID"""
        backup_file = self._create_backup_file(self.user.id, self.team.id)

        call_command("restore_user_settings", str(backup_file), target_team_id=99999)

        # Should exit gracefully
        assert not UserHomeSettings.objects.filter(user=self.user, team_id=99999).exists()

    def test_list_backups(self):
        """Test --list-backups flag"""
        # Create multiple backup files
        self._create_backup_file(self.user.id, self.team.id)
        self._create_backup_file(self.user.id, self.team.id, user_email="other@test.com")

        # Should not raise an error
        call_command("restore_user_settings", list_backups=True, backup_dir=str(self.backup_dir))

    def test_list_backups_empty_directory(self):
        """Test --list-backups when there are no backups"""
        # Clear any existing backups
        for file in self.backup_dir.glob("*.json"):
            file.unlink()

        call_command("restore_user_settings", list_backups=True, backup_dir=str(self.backup_dir))

    def test_restore_with_filename_only(self):
        """Test restoring with just a filename (looks in backup directory)"""
        backup_file = self._create_backup_file(self.user.id, self.team.id)

        # Use just the filename, not the full path
        call_command("restore_user_settings", backup_file.name, backup_dir=str(self.backup_dir))

        # Verify settings were restored
        self.user.refresh_from_db()
        assert self.user.theme_mode == "dark"

    def test_restore_only_changed_preferences(self):
        """Test that only changed user preferences are updated"""
        # Set user to have some values matching the backup
        self.user.theme_mode = "dark"  # Matches backup
        self.user.toolbar_mode = "toolbar"  # Different from backup
        self.user.save()

        backup_file = self._create_backup_file(self.user.id, self.team.id)

        call_command("restore_user_settings", str(backup_file))

        self.user.refresh_from_db()
        # Both should now match backup
        assert self.user.theme_mode == "dark"
        assert self.user.toolbar_mode == "disabled"

    def test_restore_empty_shortcuts_list(self):
        """Test restoring when backup has empty shortcuts list"""
        backup_file = self._create_backup_file(self.user.id, self.team.id, include_shortcuts=False)

        # Manually add empty shortcuts
        with open(backup_file) as f:
            data = json.load(f)
        data["shortcuts"] = []
        data["metadata"]["settings_included"].append("shortcuts")
        with open(backup_file, "w") as f:
            json.dump(data, f)

        call_command("restore_user_settings", str(backup_file))

        # Should not create any shortcuts
        assert FileSystemShortcut.objects.filter(user=self.user, team=self.team).count() == 0

    def test_restore_empty_home_settings(self):
        """Test restoring when backup has empty home settings"""
        backup_file = self._create_backup_file(self.user.id, self.team.id, include_home_settings=False)

        # Manually add empty home settings
        with open(backup_file) as f:
            data = json.load(f)
        data["home_settings"] = {}
        data["metadata"]["settings_included"].append("home_settings")
        with open(backup_file, "w") as f:
            json.dump(data, f)

        call_command("restore_user_settings", str(backup_file))

        # Should not create home settings
        assert not UserHomeSettings.objects.filter(user=self.user, team=self.team).exists()

    def test_restore_partial_backup(self):
        """Test restoring a backup that only has some categories"""
        # Create a backup with only preferences
        backup_file = self._create_backup_file(
            self.user.id, self.team.id, include_home_settings=False, include_shortcuts=False
        )

        call_command("restore_user_settings", str(backup_file))

        # User preferences should be restored
        self.user.refresh_from_db()
        assert self.user.theme_mode == "dark"

        # But home settings and shortcuts should not exist
        assert not UserHomeSettings.objects.filter(user=self.user, team=self.team).exists()
        assert FileSystemShortcut.objects.filter(user=self.user, team=self.team).count() == 0

    def test_restore_uses_latest_backup_when_none_specified(self):
        """Test that restore uses the latest backup when no file is specified"""
        import time

        # Create first backup
        backup1 = self._create_backup_file(self.user.id, self.team.id)

        # Modify the first backup to have different data
        with open(backup1) as f:
            data1 = json.load(f)
        data1["user_preferences"]["theme_mode"] = "light"
        with open(backup1, "w") as f:
            json.dump(data1, f)

        time.sleep(1.1)  # Wait to ensure different timestamp

        # Create second (newer) backup
        self._create_backup_file(self.user.id, self.team.id)

        # Restore without specifying a file (should use latest)
        call_command("restore_user_settings", backup_dir=str(self.backup_dir))

        # Should have restored from backup2 (the latest), which has theme_mode="dark"
        self.user.refresh_from_db()
        assert self.user.theme_mode == "dark"

    def test_restore_latest_backup_picks_most_recent(self):
        """Test that latest backup selection picks the most recently modified file"""
        import time

        # Create multiple backups with delays
        self._create_backup_file(self.user.id, self.team.id)
        time.sleep(1.1)
        self._create_backup_file(self.user.id, self.team.id)
        time.sleep(1.1)
        backup3 = self._create_backup_file(self.user.id, self.team.id)

        # Modify backup3 to have identifiable data
        with open(backup3) as f:
            data = json.load(f)
        data["user_preferences"]["toolbar_mode"] = "flags"
        with open(backup3, "w") as f:
            json.dump(data, f)

        # Restore without specifying file
        call_command("restore_user_settings", backup_dir=str(self.backup_dir))

        # Should use backup3 (most recent)
        self.user.refresh_from_db()
        assert self.user.toolbar_mode == "flags"

    def test_restore_latest_backup_no_backups_exist(self):
        """Test that restore handles gracefully when no backups exist"""
        # Clear any existing backups
        for file in self.backup_dir.glob("*.json"):
            file.unlink()

        # Try to restore without specifying file
        call_command("restore_user_settings", backup_dir=str(self.backup_dir))

        # Should not crash, user should remain unchanged
        self.user.refresh_from_db()
        assert self.user.theme_mode == "light"  # Original value

    def test_restore_latest_backup_nonexistent_directory(self):
        """Test that restore handles nonexistent backup directory"""
        nonexistent_dir = Path(".posthog-backups-nonexistent")

        # Try to restore from nonexistent directory
        call_command("restore_user_settings", backup_dir=str(nonexistent_dir))

        # Should not crash
        self.user.refresh_from_db()
        assert self.user.theme_mode == "light"  # Original value

    def test_restore_latest_backup_with_dry_run(self):
        """Test that dry-run works with auto-selected latest backup"""
        self._create_backup_file(self.user.id, self.team.id)

        # Restore latest with dry-run
        call_command("restore_user_settings", backup_dir=str(self.backup_dir), dry_run=True)

        # Nothing should change
        self.user.refresh_from_db()
        assert self.user.theme_mode == "light"  # Original value
