"""
Tests for feature flag cache dual-write functionality.

This ensures Django properly writes to both shared and dedicated Redis caches
when FLAGS_REDIS is configured, matching the Rust service's expectations.
"""

import json

from posthog.test.base import BaseTest
from unittest.mock import patch

from django.core.cache import cache
from django.test import override_settings

from posthog.models import FeatureFlag
from posthog.models.feature_flag import set_feature_flags_for_team_in_cache


class TestFeatureFlagCacheDualWrite(BaseTest):
    """
    Tests for the three operational modes of feature flag caching:
    1. No dedicated Redis: Write to shared cache only
    2. Dedicated Redis configured, FLAGS_REDIS_ENABLED=false: Dual-write mode
    3. Dedicated Redis configured, FLAGS_REDIS_ENABLED=true: Dedicated cache only
    """

    def setUp(self):
        super().setUp()
        cache.clear()
        # Don't create flag here to avoid signal firing with wrong cache settings
        # Each test will create its own flag as needed

    def test_mode_1_writes_to_shared_cache_only(self):
        """Mode 1: No dedicated Redis configured - writes to shared cache only"""
        # Create flag for this test
        FeatureFlag.objects.create(
            team=self.team,
            created_by=self.user,
            key="test-flag",
            active=True,
            filters={"groups": [{"rollout_percentage": 100}]},
        )

        # Default test setup has no FLAGS_REDIS configured
        with patch.object(cache, "set") as mock_shared_set:
            set_feature_flags_for_team_in_cache(self.team.project_id)

            # Should write to shared cache
            mock_shared_set.assert_called_once()
            call_args = mock_shared_set.call_args
            key = call_args[0][0]
            self.assertEqual(key, f"team_feature_flags_{self.team.project_id}")

            # Verify the serialized data contains our flag
            serialized_data = call_args[0][1]
            flags = json.loads(serialized_data)
            self.assertEqual(len(flags), 1)
            self.assertEqual(flags[0]["key"], "test-flag")

    @override_settings(
        FLAGS_REDIS_ENABLED=False,
        CACHES={
            "default": {
                "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            },
            "flags_dedicated": {
                "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            },
        },
    )
    def test_mode_2_dual_writes_to_both_caches(self):
        """Mode 2: Dedicated Redis configured but not enabled - dual-write mode (warming)"""
        from django.core.cache import caches

        # Create flag after settings override
        FeatureFlag.objects.create(
            team=self.team,
            created_by=self.user,
            key="test-flag",
            active=True,
            filters={"groups": [{"rollout_percentage": 100}]},
        )

        # Clear both caches
        caches["default"].clear()
        caches["flags_dedicated"].clear()

        # Execute the cache write
        set_feature_flags_for_team_in_cache(self.team.project_id)

        # Verify both caches received the same data
        shared_data = caches["default"].get(f"team_feature_flags_{self.team.project_id}")
        dedicated_data = caches["flags_dedicated"].get(f"team_feature_flags_{self.team.project_id}")

        # Both should have the data
        self.assertIsNotNone(shared_data)
        self.assertIsNotNone(dedicated_data)

        # Data should be identical
        self.assertEqual(shared_data, dedicated_data)

        # Verify the content
        flags = json.loads(shared_data)
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0]["key"], "test-flag")

    @override_settings(
        FLAGS_REDIS_ENABLED=False,
        CACHES={
            "default": {
                "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            },
            "flags_dedicated": {
                "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            },
        },
    )
    def test_mode_2_continues_on_dedicated_cache_failure(self):
        """Mode 2: Should not fail if dedicated cache write fails during warming"""
        from django.core.cache import caches

        # Create flag after settings override
        FeatureFlag.objects.create(
            team=self.team,
            created_by=self.user,
            key="test-flag",
            active=True,
            filters={"groups": [{"rollout_percentage": 100}]},
        )

        caches["default"].clear()
        caches["flags_dedicated"].clear()

        # Mock dedicated cache to raise an exception
        with patch.object(caches["flags_dedicated"], "set", side_effect=Exception("Redis connection failed")):
            # Should not raise an exception
            result = set_feature_flags_for_team_in_cache(self.team.project_id)

            # Should still return the flags
            self.assertEqual(len(result), 1)
            self.assertEqual(result[0].key, "test-flag")

            # Shared cache should still have the data
            shared_data = caches["default"].get(f"team_feature_flags_{self.team.project_id}")
            self.assertIsNotNone(shared_data)
            flags = json.loads(shared_data)
            self.assertEqual(len(flags), 1)

    def test_mode_2_with_multiple_flags(self):
        """Mode 2: Verify dual-write works with multiple flags"""
        # Create multiple flags without triggering signal
        FeatureFlag.objects.create(
            team=self.team,
            created_by=self.user,
            key="test-flag",
            active=True,
            filters={"groups": [{"rollout_percentage": 100}]},
        )
        FeatureFlag.objects.create(
            team=self.team,
            created_by=self.user,
            key="signal-test-flag",
            active=True,
            filters={"groups": [{"rollout_percentage": 50}]},
        )

        # Test with dual-write mode
        with override_settings(
            FLAGS_REDIS_ENABLED=False,
            CACHES={
                "default": {
                    "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                },
                "flags_dedicated": {
                    "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                },
            },
        ):
            from django.core.cache import caches

            # Get fresh cache references after settings override
            shared_cache = caches["default"]
            dedicated_cache = caches["flags_dedicated"]

            shared_cache.clear()
            dedicated_cache.clear()

            # Execute the cache write with the overridden settings
            set_feature_flags_for_team_in_cache(self.team.project_id)

            # Both caches should now have data with both flags
            shared_data = shared_cache.get(f"team_feature_flags_{self.team.project_id}")
            dedicated_data = dedicated_cache.get(f"team_feature_flags_{self.team.project_id}")

            self.assertIsNotNone(shared_data)
            self.assertIsNotNone(dedicated_data)

            # Verify both flags are present
            shared_flags = json.loads(shared_data)
            dedicated_flags = json.loads(dedicated_data)

            self.assertEqual(len(shared_flags), 2)
            self.assertEqual(len(dedicated_flags), 2)

            flag_keys = {f["key"] for f in shared_flags}
            self.assertEqual(flag_keys, {"test-flag", "signal-test-flag"})
