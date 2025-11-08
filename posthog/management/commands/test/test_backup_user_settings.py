import json
from pathlib import Path

from posthog.test.base import BaseTest

from django.core.management import call_command

from posthog.models import User
from posthog.models.file_system.file_system_shortcut import FileSystemShortcut
from posthog.models.user_home_settings import UserHomeSettings


class TestBackupUserSettingsCommand(BaseTest):
    def setUp(self):
        super().setUp()
        self.backup_dir = Path(".posthog-backups-test")

        # Create some test data
        self.user.theme_mode = "dark"
        self.user.toolbar_mode = "disabled"
        self.user.anonymize_data = True
        self.user.hedgehog_config = {"hedgehog": "test"}
        self.user.events_column_config = {"active": "TEST"}
        self.user.save()

        # Create home settings
        self.home_settings = UserHomeSettings.objects.create(
            user=self.user,
            team=self.team,
            tabs=[{"id": "tab1", "pathname": "/test"}],
            homepage={"id": "home1", "pathname": "/dashboard"},
        )

        # Create shortcuts
        self.shortcut1 = FileSystemShortcut.objects.create(
            user=self.user, team=self.team, path="test/path1", type="insight", ref="ref1", href="/link1"
        )
        self.shortcut2 = FileSystemShortcut.objects.create(
            user=self.user, team=self.team, path="test/path2", type="dashboard", ref="ref2", href="/link2"
        )

    def tearDown(self):
        super().tearDown()
        # Clean up test backups
        if self.backup_dir.exists():
            for file in self.backup_dir.glob("*.json"):
                file.unlink()
            self.backup_dir.rmdir()

    def test_backup_all_settings(self):
        """Test backing up all settings categories"""
        call_command(
            "backup_user_settings", user_id=self.user.id, team_id=self.team.id, output_dir=str(self.backup_dir)
        )

        # Check backup file was created
        backup_files = list(self.backup_dir.glob("backup_*.json"))
        assert len(backup_files) == 1

        # Load and verify backup content
        with open(backup_files[0]) as f:
            backup_data = json.load(f)

        # Verify metadata
        assert backup_data["metadata"]["user_id"] == self.user.id
        assert backup_data["metadata"]["user_email"] == self.user.email
        assert backup_data["metadata"]["team_id"] == self.team.id
        assert backup_data["metadata"]["team_name"] == self.team.name
        assert set(backup_data["metadata"]["settings_included"]) == {"user_preferences", "home_settings", "shortcuts"}

        # Verify user preferences
        assert backup_data["user_preferences"]["theme_mode"] == "dark"
        assert backup_data["user_preferences"]["toolbar_mode"] == "disabled"
        assert backup_data["user_preferences"]["anonymize_data"] is True
        assert backup_data["user_preferences"]["hedgehog_config"] == {"hedgehog": "test"}

        # Verify home settings
        assert len(backup_data["home_settings"]["tabs"]) == 1
        assert backup_data["home_settings"]["tabs"][0]["id"] == "tab1"
        assert backup_data["home_settings"]["homepage"]["id"] == "home1"

        # Verify shortcuts
        assert len(backup_data["shortcuts"]) == 2
        paths = {s["path"] for s in backup_data["shortcuts"]}
        assert paths == {"test/path1", "test/path2"}

    def test_backup_specific_category(self):
        """Test backing up only specific categories"""
        call_command(
            "backup_user_settings",
            user_id=self.user.id,
            team_id=self.team.id,
            categories=["shortcuts"],
            output_dir=str(self.backup_dir),
        )

        backup_files = list(self.backup_dir.glob("backup_*.json"))
        with open(backup_files[0]) as f:
            backup_data = json.load(f)

        # Should only have shortcuts
        assert "shortcuts" in backup_data
        assert "user_preferences" not in backup_data
        assert "home_settings" not in backup_data
        assert len(backup_data["shortcuts"]) == 2

    def test_backup_multiple_categories(self):
        """Test backing up multiple specific categories"""
        call_command(
            "backup_user_settings",
            user_id=self.user.id,
            team_id=self.team.id,
            categories=["user_preferences", "shortcuts"],
            output_dir=str(self.backup_dir),
        )

        backup_files = list(self.backup_dir.glob("backup_*.json"))
        with open(backup_files[0]) as f:
            backup_data = json.load(f)

        assert "user_preferences" in backup_data
        assert "shortcuts" in backup_data
        assert "home_settings" not in backup_data

    def test_backup_with_no_home_settings(self):
        """Test backing up when user has no home settings"""
        # Delete home settings
        UserHomeSettings.objects.filter(user=self.user, team=self.team).delete()

        call_command(
            "backup_user_settings", user_id=self.user.id, team_id=self.team.id, output_dir=str(self.backup_dir)
        )

        backup_files = list(self.backup_dir.glob("backup_*.json"))
        with open(backup_files[0]) as f:
            backup_data = json.load(f)

        assert backup_data["home_settings"] == {}

    def test_backup_with_no_shortcuts(self):
        """Test backing up when user has no shortcuts"""
        FileSystemShortcut.objects.filter(user=self.user, team=self.team).delete()

        call_command(
            "backup_user_settings", user_id=self.user.id, team_id=self.team.id, output_dir=str(self.backup_dir)
        )

        backup_files = list(self.backup_dir.glob("backup_*.json"))
        with open(backup_files[0]) as f:
            backup_data = json.load(f)

        assert backup_data["shortcuts"] == []

    def test_backup_creates_directory_if_not_exists(self):
        """Test that backup command creates output directory if it doesn't exist"""
        custom_dir = Path(".posthog-backups-custom-test")
        assert not custom_dir.exists()

        try:
            call_command("backup_user_settings", user_id=self.user.id, team_id=self.team.id, output_dir=str(custom_dir))

            assert custom_dir.exists()
            backup_files = list(custom_dir.glob("backup_*.json"))
            assert len(backup_files) == 1
        finally:
            if custom_dir.exists():
                for file in custom_dir.glob("*.json"):
                    file.unlink()
                custom_dir.rmdir()

    def test_list_users(self):
        """Test --list-users flag"""
        # Create additional test users
        User.objects.create(email="test2@posthog.com")
        User.objects.create(email="test3@posthog.com")

        # Should not raise an error and should list users
        call_command("backup_user_settings", list_users=True)

    def test_list_teams(self):
        """Test --list-teams flag"""
        call_command("backup_user_settings", list_teams=True)

    def test_backup_nonexistent_user(self):
        """Test backing up with a non-existent user ID"""
        # Should exit gracefully without creating a backup
        call_command("backup_user_settings", user_id=99999, team_id=self.team.id, output_dir=str(self.backup_dir))

        # No backup should be created
        backup_files = list(self.backup_dir.glob("backup_*.json"))
        assert len(backup_files) == 0

    def test_backup_nonexistent_team(self):
        """Test backing up with a non-existent team ID"""
        call_command("backup_user_settings", user_id=self.user.id, team_id=99999, output_dir=str(self.backup_dir))

        # No backup should be created
        backup_files = list(self.backup_dir.glob("backup_*.json"))
        assert len(backup_files) == 0

    def test_backup_filename_format(self):
        """Test that backup filename follows expected format"""
        call_command(
            "backup_user_settings", user_id=self.user.id, team_id=self.team.id, output_dir=str(self.backup_dir)
        )

        backup_files = list(self.backup_dir.glob("backup_*.json"))
        assert len(backup_files) == 1

        filename = backup_files[0].name
        assert filename.startswith(f"backup_user{self.user.id}_team{self.team.id}_")
        assert filename.endswith(".json")

    def test_multiple_backups_create_different_files(self):
        """Test that multiple backups create separate files with timestamps"""
        import time

        call_command(
            "backup_user_settings", user_id=self.user.id, team_id=self.team.id, output_dir=str(self.backup_dir)
        )
        time.sleep(1.1)  # Wait to ensure different timestamp
        call_command(
            "backup_user_settings", user_id=self.user.id, team_id=self.team.id, output_dir=str(self.backup_dir)
        )

        backup_files = list(self.backup_dir.glob("backup_*.json"))
        assert len(backup_files) == 2
        assert backup_files[0].name != backup_files[1].name

    def test_backup_with_null_json_fields(self):
        """Test backing up when user has null JSON fields"""
        self.user.hedgehog_config = None
        self.user.partial_notification_settings = None
        self.user.save()

        call_command(
            "backup_user_settings", user_id=self.user.id, team_id=self.team.id, output_dir=str(self.backup_dir)
        )

        backup_files = list(self.backup_dir.glob("backup_*.json"))
        with open(backup_files[0]) as f:
            backup_data = json.load(f)

        assert backup_data["user_preferences"]["hedgehog_config"] is None
        assert backup_data["user_preferences"]["partial_notification_settings"] is None

    def test_backup_different_user_team_combination(self):
        """Test backing up settings for different user-team combinations"""
        # Create another team and organization
        from posthog.models import Organization, Team

        org2 = Organization.objects.create(name="Test Org 2")
        team2 = Team.objects.create(organization=org2, name="Test Team 2")

        # Create settings for user on team2
        UserHomeSettings.objects.create(
            user=self.user, team=team2, tabs=[{"id": "tab_team2"}], homepage={"id": "home_team2"}
        )

        FileSystemShortcut.objects.create(
            user=self.user, team=team2, path="team2/path", type="insight", ref="ref_team2"
        )

        # Backup for team1
        call_command(
            "backup_user_settings", user_id=self.user.id, team_id=self.team.id, output_dir=str(self.backup_dir)
        )

        # Backup for team2
        call_command("backup_user_settings", user_id=self.user.id, team_id=team2.id, output_dir=str(self.backup_dir))

        backup_files = sorted(self.backup_dir.glob("backup_*.json"))
        assert len(backup_files) == 2

        # Load both backups
        with open(backup_files[0]) as f:
            backup1 = json.load(f)
        with open(backup_files[1]) as f:
            backup2 = json.load(f)

        # Find which is which
        team1_backup = backup1 if backup1["metadata"]["team_id"] == self.team.id else backup2
        team2_backup = backup2 if backup2["metadata"]["team_id"] == team2.id else backup1

        # Verify team1 has 2 shortcuts
        assert len(team1_backup["shortcuts"]) == 2

        # Verify team2 has 1 shortcut
        assert len(team2_backup["shortcuts"]) == 1
        assert team2_backup["shortcuts"][0]["path"] == "team2/path"
