"""Acceptance check for the negative-quantity bug. Lives OUTSIDE the agent's
workspace and is mounted read-only into the sandbox when verifying."""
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


@pytest.mark.parametrize("qty", [0, -5])
def test_service_rejects_non_positive_quantity(qty):
    batch = model.Batch("b1", "LAMP", 10, eta=None)
    session = FakeSession()
    with pytest.raises(model.InvalidQuantity):
        services.allocate(model.OrderLine("o1", "LAMP", qty), FakeRepository([batch]), session)
    assert batch.available_quantity == 10
    assert session.committed is False


def test_positive_quantity_still_allocates():
    batch = model.Batch("b1", "LAMP", 10, eta=None)
    ref = services.allocate(model.OrderLine("o1", "LAMP", 3), FakeRepository([batch]), FakeSession())
    assert ref == "b1" and batch.available_quantity == 7
