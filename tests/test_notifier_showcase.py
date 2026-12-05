"""Contract checks for the public replay of the offline notifier worker."""

import unittest

from tools.build_notifier_showcase import ASSET, build_replay, render_replay


class ShowcaseReplayTests(unittest.TestCase):
    def test_committed_replay_matches_the_worker(self):
        self.assertEqual(ASSET.read_text(encoding="utf-8"), render_replay())

    def test_working_retry_delivery_and_duplicate_counts(self):
        replay = build_replay()
        self.assertTrue(replay["simulation"])
        self.assertEqual(replay["schema_version"], 1)
        steps = replay["steps"]
        self.assertEqual(
            [step["id"] for step in steps],
            ["working", "queued", "retry", "delivered", "deduplicated"],
        )
        self.assertEqual(
            [(step["queue_count"], step["send_attempts"], step["accepted_count"]) for step in steps],
            [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 2, 1), (0, 2, 1)],
        )
        self.assertEqual([step["last_http_status"] for step in steps], [None, None, 503, 200, 200])
        self.assertEqual(steps[3]["elapsed_s"] - steps[2]["elapsed_s"], 3)
        for step in steps:
            self.assertEqual(set(step), {
                "id", "elapsed_s", "title", "message", "queue_count",
                "send_attempts", "accepted_count", "last_http_status",
            })


if __name__ == "__main__":
    unittest.main()
