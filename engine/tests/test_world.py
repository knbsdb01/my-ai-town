from engine.core.world import World


def test_add_and_neighbors():
    w = World(10, 10)
    w.add_entity("a", 1, 1)
    w.add_entity("b", 2, 2)
    w.add_entity("c", 9, 9)
    ns = w.neighbors(1, 1, 2.0)
    ids = [i for i, _, _ in ns]
    assert "a" in ids
    assert "b" in ids
    assert "c" not in ids


def test_neighbors_sorted_by_distance():
    w = World(10, 10)
    w.add_entity("near", 1.5, 1.0)
    w.add_entity("far", 3.0, 1.0)
    ns = w.neighbors(1, 1, 3.0)
    ids = [i for i, _, _ in ns]
    assert ids[0] == "near"
    assert ids[1] == "far"


def test_bounds():
    w = World(10, 10)
    assert w.in_bounds(0, 0)
    assert not w.in_bounds(10, 0)
    try:
        w.add_entity("x", 11, 0)
        assert False, "should raise"
    except ValueError:
        pass


def test_remove_entity():
    w = World(10, 10)
    w.add_entity("a", 1, 1)
    w.remove_entity("a")
    assert len(w) == 0
