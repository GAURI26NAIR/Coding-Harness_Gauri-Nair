"""Protected feature + regression checks for the deallocate feature.
Lives OUTSIDE the agent's workspace; mounted read-only at /acceptance."""
import pytest

import model
import services


class FakeRepository:
    def __init__(self, batches):
        self._batches = set(batches)

    def list(self):
        return list(self._batches)


class FakeSession:
    committed = False

    def commit(self):
        self.committed = True


def _allocated(qty=3):
    batch = model.Batch("b1", "LAMP", 10, eta=None)
    line = model.OrderLine("o1", "LAMP", qty)
    batch.allocate(line)
    return batch, line


def test_service_deallocate_restores_stock_and_commits():
    batch, line = _allocated()
    session = FakeSession()
    ref = services.deallocate(line, FakeRepository([batch]), session)
    assert ref == "b1"
    assert batch.available_quantity == 10
    assert session.committed is True


def test_model_deallocate_picks_the_batch_holding_the_line():
    other = model.Batch("b0", "LAMP", 10, eta=None)
    batch, line = _allocated()
    assert model.deallocate(line, [other, batch]) == "b1"
    assert other.available_quantity == 10 and batch.available_quantity == 10


def test_not_allocated_line_raises_and_does_not_commit():
    batch = model.Batch("b1", "LAMP", 10, eta=None)
    session = FakeSession()
    with pytest.raises(model.NotAllocated):
        services.deallocate(model.OrderLine("o9", "LAMP", 1), FakeRepository([batch]), session)
    assert session.committed is False


def test_invalid_sku_raises_and_does_not_commit():
    batch, _ = _allocated()
    session = FakeSession()
    with pytest.raises(services.InvalidSku):
        services.deallocate(model.OrderLine("o1", "NOPE", 3), FakeRepository([batch]), session)
    assert session.committed is False


def test_existing_allocate_callers_still_work():
    batch = model.Batch("b1", "LAMP", 10, eta=None)
    session = FakeSession()
    assert services.allocate(model.OrderLine("o2", "LAMP", 4), FakeRepository([batch]), session) == "b1"
    assert batch.available_quantity == 6 and session.committed
