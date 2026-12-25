import sys
import threading
import time
import types

import src.utils.decision_engine as de


def test_get_laya_router_initializes_once_under_concurrency(monkeypatch):
    """Verify parallel callers initialize the local Laya Router singleton exactly once."""
    init_count = 0
    count_lock = threading.Lock()

    class FakeRouter:
        def __init__(self, default="english", device=None):
            nonlocal init_count
            time.sleep(0.05)  # force thread overlap if unlocked
            with count_lock:
                init_count += 1
            self.default = default
            self.device = device

    fake_laya = types.ModuleType("laya")
    fake_laya.Router = FakeRouter

    monkeypatch.setattr(de, "_LAYA_ROUTER", None)
    monkeypatch.setattr(de, "_LAYA_FAILED_AT", None)
    monkeypatch.setitem(sys.modules, "laya", fake_laya)

    results = []
    barrier = threading.Barrier(4)

    def worker():
        barrier.wait()
        results.append(de.get_laya_router())

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert init_count == 1
    assert len(results) == 4
    assert all(r is results[0] for r in results)
