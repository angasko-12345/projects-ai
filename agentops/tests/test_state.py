import unittest

from agentops.state import StateStore
from agentops.tasks import Task, TaskStatus


class StateStoreTests(unittest.TestCase):
    def setUp(self):
        self.state = StateStore(":memory:")
        self.workflow_id = self.state.create_workflow("test workflow")

    def tearDown(self):
        self.state.close()

    def test_ready_tasks_follow_dependencies(self):
        first = self.state.add_task(Task("first", "implementation", self.workflow_id))
        second = self.state.add_task(
            Task("second", "review", self.workflow_id, dependencies=(first.id,))
        )
        self.assertEqual([task.id for task in self.state.ready_tasks(self.workflow_id)], [first.id])
        first.status = TaskStatus.PASSED
        self.state.update_task(first)
        self.assertEqual(
            [task.id for task in self.state.ready_tasks(self.workflow_id)], [second.id]
        )

    def test_failed_dependency_blocks_dependent_task(self):
        first = self.state.add_task(Task("first", "implementation", self.workflow_id))
        second = self.state.add_task(
            Task("second", "review", self.workflow_id, dependencies=(first.id,))
        )
        first.status = TaskStatus.FAILED
        self.state.update_task(first)
        self.assertEqual(self.state.ready_tasks(self.workflow_id), [])
        self.assertEqual(self.state.get_task(second.id).status, TaskStatus.BLOCKED)

    def test_delete_task_refuses_to_orphan_pending_dependents(self):
        upstream = self.state.add_task(Task("upstream", "implementation", self.workflow_id))
        downstream = self.state.add_task(
            Task("downstream", "review", self.workflow_id, dependencies=(upstream.id,))
        )

        with self.assertRaisesRegex(ValueError, "dependency"):
            self.state.delete_task(upstream.id)

        self.assertEqual(self.state.get_task(upstream.id).status, TaskStatus.PENDING)
        self.assertEqual(self.state.get_task(downstream.id).status, TaskStatus.PENDING)
        self.assertEqual([t.id for t in self.state.ready_tasks(self.workflow_id)], [upstream.id])

    def test_count_interrupted_work_mirrors_recover_all(self):
        """The banner's read-only counts must equal what recovery reaps."""
        from agentops.agent_run import AgentRunContext

        task = self.state.add_task(Task("stranded", "implementation", self.workflow_id))
        claimed = self.state.claim_task(task.id)
        self.assertIsNotNone(claimed)  # RUNNING -> counted and recoverable
        self.state.create_agent_run(
            AgentRunContext(workflow_id=self.workflow_id, task_id=task.id)
        )  # PENDING
        counted = self.state.count_interrupted_work()
        recovered = self.state.recover_all()
        self.assertEqual(counted, recovered)
        self.assertEqual(counted["agent_runs"], 1)
        self.assertEqual(counted["tasks"], 1)
        self.assertEqual(counted["workflows"], 1)
        # Recovery consumed the interruption: nothing left to count.
        self.assertEqual(
            self.state.count_interrupted_work(),
            {"agent_runs": 0, "verification_runs": 0, "tasks": 0, "workflows": 0},
        )

    def _between_waves_workflow(self):
        """Architect PASSED, implementation still PENDING, header pending."""
        arch = self.state.add_task(Task("plan", "architecture", self.workflow_id))
        arch.status = TaskStatus.PASSED
        self.state.update_task(arch)
        impl = self.state.add_task(
            Task("implement", "implementation", self.workflow_id, dependencies=(arch.id,))
        )
        return arch, impl

    def test_between_waves_wedge_is_counted_and_recovered(self):
        arch, impl = self._between_waves_workflow()
        counted = self.state.count_interrupted_work()
        self.assertEqual(counted["workflows"], 1)
        self.assertEqual(counted["tasks"], 1)
        recovered = self.state.recover_all()
        self.assertEqual(counted, recovered)
        recovered_impl = self.state.get_task(impl.id)
        self.assertEqual(recovered_impl.status, TaskStatus.BLOCKED)
        self.assertIn("interrupted", (recovered_impl.result or "").lower())
        self.assertEqual(self.state.get_task(arch.id).status, TaskStatus.PASSED)
        self.assertEqual(self.state.get_workflow(self.workflow_id).status, TaskStatus.BLOCKED)
        # A second pass changes nothing and counts nothing.
        self.assertEqual(
            self.state.recover_all(),
            {"agent_runs": 0, "verification_runs": 0, "tasks": 0, "workflows": 0},
        )
        self.assertEqual(self.state.count_interrupted_work()["workflows"], 0)

    def test_header_running_wedge_is_counted_and_recovered(self):
        arch, impl = self._between_waves_workflow()
        claimed = self.state.claim_task(impl.id)
        self.assertIsNotNone(claimed)
        self.state.refresh_workflow_status(self.workflow_id)
        self.assertEqual(self.state.get_workflow(self.workflow_id).status, TaskStatus.RUNNING)
        # Simulate a kill between waves: the task falls back to PENDING in
        # the row (started_at preserved) while the header stays RUNNING.
        claimed.status = TaskStatus.PENDING
        self.state.update_task(claimed)
        counted = self.state.count_interrupted_work()
        self.assertGreaterEqual(counted["workflows"], 1)
        self.assertGreaterEqual(counted["tasks"], 1)
        self.state.recover_all()
        self.assertEqual(self.state.get_task(impl.id).status, TaskStatus.BLOCKED)
        self.assertEqual(self.state.get_task(arch.id).status, TaskStatus.PASSED)
        self.assertNotEqual(self.state.get_workflow(self.workflow_id).status, TaskStatus.RUNNING)
        self.assertEqual(self.state.count_interrupted_work()["workflows"], 0)

    def test_pending_dependent_of_recovered_running_task_is_blocked(self):
        arch = self.state.add_task(Task("plan", "architecture", self.workflow_id))
        arch.status = TaskStatus.PASSED
        self.state.update_task(arch)
        impl = self.state.add_task(
            Task("implement", "implementation", self.workflow_id, dependencies=(arch.id,))
        )
        review = self.state.add_task(
            Task("review", "review", self.workflow_id, dependencies=(impl.id,))
        )
        self.state.claim_task(impl.id)
        counted = self.state.count_interrupted_work()
        self.assertEqual(counted["tasks"], 2)
        self.assertEqual(counted["workflows"], 1)
        self.state.recover_all()
        self.assertEqual(self.state.get_task(impl.id).status, TaskStatus.FAILED)
        self.assertEqual(self.state.get_task(review.id).status, TaskStatus.BLOCKED)
        self.assertEqual(self.state.get_task(arch.id).status, TaskStatus.PASSED)
        self.assertEqual(self.state.get_workflow(self.workflow_id).status, TaskStatus.FAILED)

    def test_fresh_never_started_workflow_is_not_flagged(self):
        task = self.state.add_task(Task("work", "implementation", self.workflow_id))
        self.assertEqual(
            self.state.count_interrupted_work(),
            {"agent_runs": 0, "verification_runs": 0, "tasks": 0, "workflows": 0},
        )
        self.assertEqual(
            self.state.recover_all(),
            {"agent_runs": 0, "verification_runs": 0, "tasks": 0, "workflows": 0},
        )
        self.assertEqual(self.state.get_task(task.id).status, TaskStatus.PENDING)
        self.assertEqual(self.state.get_workflow(self.workflow_id).status, TaskStatus.PENDING)

    def test_active_marker_skips_between_waves_workflow(self):
        _, impl = self._between_waves_workflow()
        self.state.register_active_workflow(self.workflow_id)
        try:
            self.assertEqual(self.state.count_interrupted_work()["workflows"], 0)
            self.assertEqual(self.state.recover_all()["tasks"], 0)
            self.assertEqual(self.state.get_task(impl.id).status, TaskStatus.PENDING)
        finally:
            self.state.unregister_active_workflow(self.workflow_id)
        self.assertEqual(self.state.count_interrupted_work()["workflows"], 1)

    def test_events_list_in_insertion_order(self):
        self.state.event(self.workflow_id, None, "first", "one")
        self.state.event(self.workflow_id, None, "second", "two")
        kinds = [row["kind"] for row in self.state.list_events(self.workflow_id)]
        self.assertEqual(kinds, ["first", "second"])
        # Phase 1: legacy events are plain dicts, never sqlite3.Row.
        self.assertIsInstance(self.state.list_events(self.workflow_id)[0], dict)

    def test_workflows_list_newest_first_with_pagination(self):
        second = self.state.create_workflow("second workflow")
        third = self.state.create_workflow("third workflow")
        self.assertEqual(self.state.count_workflows(), 3)
        fetched = self.state.get_workflow(second)
        self.assertIsNotNone(fetched)
        assert fetched is not None
        self.assertEqual(fetched.id, second)
        self.assertEqual(fetched.description, "second workflow")
        self.assertIsNone(self.state.get_workflow("missing-workflow"))
        page = self.state.list_workflows(limit=2, offset=0)
        self.assertEqual([w.id for w in page], [third, second])
        page = self.state.list_workflows(limit=2, offset=2)
        self.assertEqual([w.id for w in page], [self.workflow_id])
        latest = self.state.latest_workflow()
        assert latest is not None
        self.assertEqual(latest.id, third)
        with self.assertRaises(ValueError):
            self.state.list_workflows(limit=-1)

    def test_state_path_inside_a_file_refuses_with_a_clear_error(self):
        # A repository path pointing at a file (or any non-directory)
        # must fail fast with the path in the message, not surface as a
        # raw "unable to open database file" from deep inside SQLite.
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "not-a-directory"
            marker.write_text("x", encoding="utf-8")
            with self.assertRaises(OSError) as failure:
                StateStore(marker / ".agentops" / "state.sqlite")
            self.assertIn(str(marker), str(failure.exception))

    def test_unwritable_state_directory_refuses_with_a_clear_error(self):
        # Windows ACLs do not reliably deny the test process, so the
        # unwritable directory is simulated at the probe seam: a failed
        # probe must surface as an OSError naming the state directory,
        # never as a raw SQLite open error.
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory) / ".agentops"
            with patch(
                "agentops.state.tempfile.NamedTemporaryFile",
                side_effect=PermissionError(13, "Permission denied"),
            ):
                with self.assertRaises(OSError) as failure:
                    StateStore(state_dir / "state.sqlite")
            self.assertIn(str(state_dir), str(failure.exception))
