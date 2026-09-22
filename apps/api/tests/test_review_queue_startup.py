"""Startup queue upgrades remain bounded and stop immediately when caught up."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from cpdi_api.runtime import _backfill_review_queue


@pytest.mark.parametrize("remaining, expected_batches", [(False, 1), (True, 10)])
def test_startup_backfill_has_a_hard_work_bound(remaining, expected_batches):
    state, logger = MagicMock(), MagicMock()
    queue = state.write.return_value.__enter__.return_value.review_queue
    queue.backfill.return_value = SimpleNamespace(processed=100, remaining=remaining)
    _backfill_review_queue(state, logger)
    assert state.write.call_count == expected_batches
    assert queue.backfill.call_count == expected_batches
    for call in queue.backfill.call_args_list:
        context = call.args[0]
        assert context.principal_id == "dagster-callback"
        assert context.tenant_id is None
        assert call.kwargs == {"limit": 100}
    logger.info.assert_called_once_with("review_queue_projection_backfill", remaining=remaining)
