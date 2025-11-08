import json
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand
from django.db import transaction

from posthog.models import Team, User
from posthog.models.file_system.file_system_shortcut import FileSystemShortcut
from posthog.models.user_home_settings import UserHomeSettings


class Command(BaseCommand):
    help = "Restore local development user settings from backup"

    BACKUP_DIR = Path(".posthog/backups/")

    def add_arguments(self, parser):
        parser.add_argument(
            "backup_file",
            type=str,
            nargs="?",
            help="Path to backup file to restore (defaults to latest backup if not specified)",
        )
        parser.add_argument(
            "--list-backups",
            action="store_true",
            help="List available backup files",
        )
        parser.add_argument(
            "--backup-dir",
            type=str,
            help=f"Custom backup directory (default: {self.BACKUP_DIR})",
        )
        parser.add_argument(
            "--categories",
            type=str,
            nargs="+",
            choices=["user_preferences", "home_settings", "shortcuts", "all"],
            default=["all"],
            help="Which settings to restore (default: all)",
        )
        parser.add_argument(
            "--target-user-id",
            type=int,
            help="Restore to a different user ID (default: use user from backup)",
        )
        parser.add_argument(
            "--target-team-id",
            type=int,
            help="Restore to a different team ID (default: use team from backup)",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would be restored without making changes",
        )
        parser.add_argument(
            "--overwrite-shortcuts",
            action="store_true",
            help="Delete existing shortcuts before restoring (default: merge)",
        )

    def handle(self, *args, **options):
        backup_dir = Path(options["backup_dir"]) if options["backup_dir"] else self.BACKUP_DIR

        # Handle list command
        if options["list_backups"]:
            self._list_backups(backup_dir)
            return

        # Get backup file (use latest if not specified)
        backup_file = options.get("backup_file")
        if not backup_file:
            backup_path = self._get_latest_backup(backup_dir)
            if not backup_path:
                return
        else:
            backup_path = Path(backup_file)
            if not backup_path.exists():
                # Try looking in backup directory
                backup_path = backup_dir / backup_file
                if not backup_path.exists():
                    self.stdout.write(self.style.ERROR(f"Backup file not found: {backup_file}"))
                    self.stdout.write("Use --list-backups to see available backups")
                    return

        # Load backup data
        try:
            with open(backup_path) as f:
                backup_data = json.load(f)
        except json.JSONDecodeError as e:
            self.stdout.write(self.style.ERROR(f"Invalid JSON in backup file: {e}"))
            return
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Error reading backup file: {e}"))
            return

        # Validate backup structure
        if "metadata" not in backup_data:
            self.stdout.write(self.style.ERROR("Invalid backup file: missing metadata"))
            return

        metadata = backup_data["metadata"]

        # Determine target user and team
        target_user_id = options.get("target_user_id") or metadata.get("user_id")
        target_team_id = options.get("target_team_id") or metadata.get("team_id")

        if not target_user_id or not target_team_id:
            self.stdout.write(self.style.ERROR("Could not determine target user or team"))
            return

        # Get target user and team
        try:
            target_user = User.objects.get(pk=target_user_id)
        except User.DoesNotExist:
            self.stdout.write(self.style.ERROR(f"Target user {target_user_id} does not exist!"))
            return

        try:
            target_team = Team.objects.get(pk=target_team_id)
        except Team.DoesNotExist:
            self.stdout.write(self.style.ERROR(f"Target team {target_team_id} does not exist!"))
            return

        # Determine which settings to restore
        settings_to_restore = options["categories"]
        if "all" in settings_to_restore:
            settings_to_restore = [k for k in ["user_preferences", "home_settings", "shortcuts"] if k in backup_data]

        # Show restore plan
        self.stdout.write(self.style.SUCCESS(f"\nRestore plan:"))
        self.stdout.write(f"  From backup: {backup_path.name}")
        self.stdout.write(f"  Backed up at: {metadata.get('backed_up_at')}")
        self.stdout.write(f"  Original user: {metadata.get('user_email')} (ID: {metadata.get('user_id')})")
        self.stdout.write(f"  Original team: {metadata.get('team_name')} (ID: {metadata.get('team_id')})")
        self.stdout.write(f"\n  Target user: {target_user.email} (ID: {target_user.id})")
        self.stdout.write(f"  Target team: {target_team.name} (ID: {target_team.id})")
        self.stdout.write(f"  Settings to restore: {', '.join(settings_to_restore)}")

        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("\n[DRY RUN] No changes will be made\n"))
        else:
            self.stdout.write("")

        # Restore each category
        with transaction.atomic():
            if "user_preferences" in settings_to_restore and "user_preferences" in backup_data:
                self._restore_user_preferences(target_user, backup_data["user_preferences"], dry_run=options["dry_run"])

            if "home_settings" in settings_to_restore and "home_settings" in backup_data:
                self._restore_home_settings(
                    target_user, target_team, backup_data["home_settings"], dry_run=options["dry_run"]
                )

            if "shortcuts" in settings_to_restore and "shortcuts" in backup_data:
                self._restore_shortcuts(
                    target_user,
                    target_team,
                    backup_data["shortcuts"],
                    overwrite=options["overwrite_shortcuts"],
                    dry_run=options["dry_run"],
                )

            if options["dry_run"]:
                self.stdout.write(self.style.WARNING("\n[DRY RUN] Rolling back transaction"))
                transaction.set_rollback(True)

        if not options["dry_run"]:
            self.stdout.write(self.style.SUCCESS("\n✓ Restore completed successfully!"))
        else:
            self.stdout.write(self.style.SUCCESS("\n✓ Dry run completed (no changes made)"))

    def _get_latest_backup(self, backup_dir: Path) -> Path | None:
        """Get the most recent backup file from the backup directory"""
        if not backup_dir.exists():
            self.stdout.write(self.style.ERROR(f"Backup directory does not exist: {backup_dir}"))
            self.stdout.write("Use backup_user_settings to create a backup first")
            return None

        backup_files = sorted(backup_dir.glob("backup_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)

        if not backup_files:
            self.stdout.write(self.style.ERROR(f"No backup files found in {backup_dir}"))
            self.stdout.write("Use backup_user_settings to create a backup first")
            return None

        latest = backup_files[0]
        self.stdout.write(self.style.SUCCESS(f"Using latest backup: {latest.name}"))
        return latest

    def _list_backups(self, backup_dir: Path):
        """List all backup files in the backup directory"""
        if not backup_dir.exists():
            self.stdout.write(self.style.WARNING(f"Backup directory does not exist: {backup_dir}"))
            return

        backup_files = sorted(backup_dir.glob("backup_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)

        if not backup_files:
            self.stdout.write(self.style.WARNING(f"No backup files found in {backup_dir}"))
            return

        self.stdout.write(self.style.SUCCESS(f"\nAvailable backups in {backup_dir}:\n"))

        for backup_file in backup_files:
            try:
                with open(backup_file) as f:
                    data = json.load(f)
                    metadata = data.get("metadata", {})

                self.stdout.write(f"  {backup_file.name}")
                self.stdout.write(f"    Backed up: {metadata.get('backed_up_at', 'unknown')}")
                self.stdout.write(
                    f"    User: {metadata.get('user_email', 'unknown')} (ID: {metadata.get('user_id', '?')})"
                )
                self.stdout.write(
                    f"    Team: {metadata.get('team_name', 'unknown')} (ID: {metadata.get('team_id', '?')})"
                )
                self.stdout.write(f"    Settings: {', '.join(metadata.get('settings_included', []))}")
                self.stdout.write("")
            except Exception as e:
                self.stdout.write(f"  {backup_file.name} (error reading: {e})")
                self.stdout.write("")

    def _restore_user_preferences(self, user: User, preferences: dict[str, Any], dry_run: bool = False):
        """Restore user preference fields"""
        fields_to_restore = [
            "theme_mode",
            "partial_notification_settings",
            "hedgehog_config",
            "events_column_config",
            "has_seen_product_intro_for",
            "toolbar_mode",
            "anonymize_data",
            "email_opt_in",
        ]

        changes = []
        for field in fields_to_restore:
            if field in preferences:
                old_value = getattr(user, field)
                new_value = preferences[field]
                if old_value != new_value:
                    changes.append(f"{field}: {old_value} → {new_value}")
                    if not dry_run:
                        setattr(user, field, new_value)

        if changes:
            self.stdout.write(f"  {'[DRY RUN] Would restore' if dry_run else '✓ Restored'} user preferences:")
            for change in changes:
                self.stdout.write(f"    - {change}")
            if not dry_run:
                user.save()
        else:
            self.stdout.write(f"  ⚠ No changes needed for user preferences")

    def _restore_home_settings(self, user: User, team: Team, settings_data: dict[str, Any], dry_run: bool = False):
        """Restore user home settings"""
        if not settings_data:
            self.stdout.write(f"  ⚠ No home settings in backup")
            return

        try:
            home_settings = UserHomeSettings.objects.get(user=user, team=team)
            action = "Update"
        except UserHomeSettings.DoesNotExist:
            home_settings = UserHomeSettings(user=user, team=team)
            action = "Create"

        home_settings.tabs = settings_data.get("tabs", [])
        home_settings.homepage = settings_data.get("homepage", {})

        tab_count = len(home_settings.tabs)
        homepage_status = "set" if home_settings.homepage else "not set"

        self.stdout.write(f"  {'[DRY RUN] Would ' + action.lower() if dry_run else '✓ ' + action + 'd'} home settings:")
        self.stdout.write(f"    - Pinned tabs: {tab_count}")
        self.stdout.write(f"    - Homepage: {homepage_status}")

        if not dry_run:
            home_settings.save()

    def _restore_shortcuts(
        self,
        user: User,
        team: Team,
        shortcuts_data: list[dict[str, Any]],
        overwrite: bool = False,
        dry_run: bool = False,
    ):
        """Restore file system shortcuts"""
        if not shortcuts_data:
            self.stdout.write(f"  ⚠ No shortcuts in backup")
            return

        if overwrite:
            existing_count = FileSystemShortcut.objects.filter(user=user, team=team).count()
            if existing_count > 0:
                self.stdout.write(
                    f"  {'[DRY RUN] Would delete' if dry_run else '✓ Deleted'} {existing_count} existing shortcut(s)"
                )
                if not dry_run:
                    FileSystemShortcut.objects.filter(user=user, team=team).delete()

        created_count = 0
        skipped_count = 0

        for shortcut_data in shortcuts_data:
            # Check if shortcut already exists (by path)
            exists = FileSystemShortcut.objects.filter(
                user=user, team=team, path=shortcut_data["path"], type=shortcut_data["type"]
            ).exists()

            if exists and not overwrite:
                skipped_count += 1
                continue

            if not dry_run:
                FileSystemShortcut.objects.create(
                    user=user,
                    team=team,
                    path=shortcut_data["path"],
                    type=shortcut_data["type"],
                    ref=shortcut_data.get("ref"),
                    href=shortcut_data.get("href"),
                )
            created_count += 1

        if created_count > 0:
            self.stdout.write(f"  {'[DRY RUN] Would create' if dry_run else '✓ Created'} {created_count} shortcut(s)")
        if skipped_count > 0:
            self.stdout.write(
                f"  ⚠ Skipped {skipped_count} existing shortcut(s) (use --overwrite-shortcuts to replace)"
            )
