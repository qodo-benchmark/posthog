import json
from datetime import datetime
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand

from posthog.models import Team, User
from posthog.models.file_system.file_system_shortcut import FileSystemShortcut
from posthog.models.user_home_settings import UserHomeSettings


class Command(BaseCommand):
    help = "Backup local development user settings (shortcuts, home settings, preferences)"

    BACKUP_DIR = Path(".posthog/backups")

    # Define available settings categories
    AVAILABLE_SETTINGS = {
        "user_preferences": "User preferences (theme, notifications, hedgehog config, etc.)",
        "home_settings": "Home settings (tabs, homepage per team)",
        "shortcuts": "File system shortcuts",
    }

    def add_arguments(self, parser):
        parser.add_argument(
            "--user-id",
            type=int,
            help="User ID to backup (required unless only one user exists; use --list-users to see available users)",
        )
        parser.add_argument(
            "--team-id",
            type=int,
            help="Team ID to backup (required unless only one team exists; use --list-teams to see available teams)",
        )
        parser.add_argument(
            "--categories",
            type=str,
            nargs="+",
            choices=[*list(self.AVAILABLE_SETTINGS.keys()), "all"],
            default=["all"],
            help=f"Which settings to backup: {', '.join(self.AVAILABLE_SETTINGS.keys())}, all (default: all)",
        )
        parser.add_argument(
            "--output-dir",
            type=str,
            help=f"Custom output directory (default: {self.BACKUP_DIR})",
        )
        parser.add_argument(
            "--list-users",
            action="store_true",
            help="List all users and exit",
        )
        parser.add_argument(
            "--list-teams",
            action="store_true",
            help="List all teams and exit",
        )

    def handle(self, *args, **options):
        # Handle list commands
        if options["list_users"]:
            self._list_users()
            return

        if options["list_teams"]:
            self._list_teams()
            return

        # Get user
        user = self._get_user(options["user_id"])
        if not user:
            return

        # Get team
        team = self._get_team(options["team_id"])
        if not team:
            return

        # Determine which settings to backup
        settings_to_backup = options["categories"]
        if "all" in settings_to_backup:
            settings_to_backup = list(self.AVAILABLE_SETTINGS.keys())

        # Setup backup directory
        backup_dir = Path(options["output_dir"]) if options["output_dir"] else self.BACKUP_DIR
        backup_dir.mkdir(parents=True, exist_ok=True)

        # Create backup metadata
        backup_data: dict[str, Any] = {
            "metadata": {
                "backed_up_at": datetime.now().isoformat(),
                "user_id": user.id,
                "user_email": user.email,
                "team_id": team.id,
                "team_name": team.name,
                "settings_included": settings_to_backup,
            }
        }

        self.stdout.write(self.style.SUCCESS(f"\nBacking up settings for:"))
        self.stdout.write(f"  User: {user.email} (ID: {user.id})")
        self.stdout.write(f"  Team: {team.name} (ID: {team.id})")
        self.stdout.write(f"  Settings: {', '.join(settings_to_backup)}\n")

        # Backup each category
        if "user_preferences" in settings_to_backup:
            backup_data["user_preferences"] = self._backup_user_preferences(user)

        if "home_settings" in settings_to_backup:
            backup_data["home_settings"] = self._backup_home_settings(user, team)

        if "shortcuts" in settings_to_backup:
            backup_data["shortcuts"] = self._backup_shortcuts(user, team)

        # Write backup file
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"backup_user{user.id}_team{team.id}_{timestamp}.json"
        filepath = backup_dir / filename

        with open(filepath, "w") as f:
            json.dump(backup_data, f, indent=2, default=str)

        self.stdout.write(self.style.SUCCESS(f"\n✓ Backup saved to: {filepath}"))
        self._print_backup_summary(backup_data)

    def _list_users(self):
        """List all users in the system"""
        users = User.objects.all().order_by("id")
        if not users:
            self.stdout.write(self.style.WARNING("No users found!"))
            return

        self.stdout.write(self.style.SUCCESS("\nAvailable users:"))
        for user in users:
            self.stdout.write(f"  ID: {user.id:3d} | Email: {user.email}")

    def _list_teams(self):
        """List all teams in the system"""
        teams = Team.objects.all().order_by("id")
        if not teams:
            self.stdout.write(self.style.WARNING("No teams found!"))
            return

        self.stdout.write(self.style.SUCCESS("\nAvailable teams:"))
        for team in teams:
            org_name = team.organization.name if team.organization else "No org"
            self.stdout.write(f"  ID: {team.id:3d} | Name: {team.name} | Org: {org_name}")

    def _get_user(self, user_id: int | None) -> User | None:
        """Get user by ID or auto-select if only one exists"""
        if user_id:
            try:
                return User.objects.get(pk=user_id)
            except User.DoesNotExist:
                self.stdout.write(self.style.ERROR(f"User with ID {user_id} does not exist!"))
                self.stdout.write("Use --list-users to see available users")
                return None

        # Auto-select if only one user exists
        users = User.objects.all().order_by("id")
        if not users:
            self.stdout.write(self.style.ERROR("No users found!"))
            return None

        if len(users) == 1:
            user = users.first()
            assert user is not None
            self.stdout.write(f"Using only available user: {user.email}")
            return user

        self.stdout.write(self.style.WARNING("\nNo user specified. Use --user-id or --list-users"))
        return None

    def _get_team(self, team_id: int | None) -> Team | None:
        """Get team by ID or auto-select if only one exists"""
        if team_id:
            try:
                return Team.objects.get(pk=team_id)
            except Team.DoesNotExist:
                self.stdout.write(self.style.ERROR(f"Team with ID {team_id} does not exist!"))
                self.stdout.write("Use --list-teams to see available teams")
                return None

        # Auto-select if only one team exists
        teams = Team.objects.all().order_by("id")
        if not teams:
            self.stdout.write(self.style.ERROR("No teams found!"))
            return None

        if len(teams) == 1:
            team = teams.first()
            assert team is not None
            self.stdout.write(f"Using only available team: {team.name}")
            return team

        self.stdout.write(self.style.WARNING("\nNo team specified. Use --team-id or --list-teams"))
        return None

    def _backup_user_preferences(self, user: User) -> dict[str, Any]:
        """Backup user preference fields"""
        preferences = {
            "theme_mode": user.theme_mode,
            "partial_notification_settings": user.partial_notification_settings,
            "hedgehog_config": user.hedgehog_config,
            "events_column_config": user.events_column_config,
            "has_seen_product_intro_for": user.has_seen_product_intro_for,
            "toolbar_mode": user.toolbar_mode,
            "anonymize_data": user.anonymize_data,
            "email_opt_in": user.email_opt_in,
        }

        self.stdout.write(f"  ✓ Backed up user preferences")
        return preferences

    def _backup_home_settings(self, user: User, team: Team) -> dict[str, Any]:
        """Backup user home settings for the specified team"""
        try:
            home_settings = UserHomeSettings.objects.get(user=user, team=team)
            settings_data = {
                "tabs": home_settings.tabs,
                "homepage": home_settings.homepage,
                "updated_at": home_settings.updated_at.isoformat(),
            }
            self.stdout.write(f"  ✓ Backed up home settings")
            return settings_data
        except UserHomeSettings.DoesNotExist:
            self.stdout.write(f"  ⚠ No home settings found for this user/team combination")
            return {}

    def _backup_shortcuts(self, user: User, team: Team) -> list[dict[str, Any]]:
        """Backup file system shortcuts for the specified user/team"""
        shortcuts = FileSystemShortcut.objects.filter(user=user, team=team).order_by("created_at")

        shortcuts_data = [
            {
                "path": shortcut.path,
                "type": shortcut.type,
                "ref": shortcut.ref,
                "href": shortcut.href,
                "created_at": shortcut.created_at.isoformat(),
            }
            for shortcut in shortcuts
        ]

        count = len(shortcuts_data)
        if count > 0:
            self.stdout.write(f"  ✓ Backed up {count} shortcut(s)")
        else:
            self.stdout.write(f"  ⚠ No shortcuts found for this user/team combination")

        return shortcuts_data

    def _print_backup_summary(self, backup_data: dict[str, Any]):
        """Print a summary of what was backed up"""
        self.stdout.write("\nBackup summary:")

        if "user_preferences" in backup_data:
            prefs = backup_data["user_preferences"]
            self.stdout.write(f"  User preferences:")
            self.stdout.write(f"    - Theme mode: {prefs.get('theme_mode', 'not set')}")
            self.stdout.write(f"    - Toolbar mode: {prefs.get('toolbar_mode', 'not set')}")

        if "home_settings" in backup_data:
            home = backup_data["home_settings"]
            if home:
                tab_count = len(home.get("tabs", []))
                self.stdout.write(f"  Home settings:")
                self.stdout.write(f"    - Pinned tabs: {tab_count}")
                self.stdout.write(f"    - Homepage: {'set' if home.get('homepage') else 'not set'}")

        if "shortcuts" in backup_data:
            shortcuts = backup_data["shortcuts"]
            self.stdout.write(f"  Shortcuts: {len(shortcuts)} item(s)")
