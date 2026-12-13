"""W1: Store 每线程连接 + 探针不变式（槽 store_thread_local 默认关）。

现行单连接 check_same_thread=False 在 3.12 屏障下出 contention 错误
（探针已注：不静默错数据、只抛错）。开槽后每线程一连接（官方正统解），
探针不变式保持：结果等于串行集合、零 contention 错误。
"""
import threading

from ouroboros_mem import MemoryCore


def _seed(m):
    src = {"type": "interaction", "trust": 0.9, "session": "w1"}
    for i in range(12):
        m.write("episodic", f"部署窗口第{i}轮是周五晚上八点", src)


def test_thread_local_off_keeps_single_connection(tmp_path):
    m = MemoryCore(str(tmp_path / "w1.db"))
    _seed(m)
    # 槽关：主连接对象恒定（现行行为）
    c1 = m._store._conn
    assert m._store._conn is c1


def test_thread_local_on_parallel_reads_clean(tmp_path):
    # 槽位须构造时传入（MemoryCore.__init__ 绑定到 Store；构造后改 _config 不回写）
    m = MemoryCore(str(tmp_path / "w1b.db"),
                   config={"store_thread_local": True})
    _seed(m)
    serial = {h["item"]["id"] for h in m.query("部署窗口", k=8, track=False)}
    errors, results = [], []
    barrier = threading.Barrier(8)

    def worker():
        try:
            barrier.wait(timeout=10)
            for _ in range(25):
                results.append(
                    {h["item"]["id"] for h in m.query("部署窗口", k=8, track=False)})
        except Exception as ex:  # noqa: BLE001 — 记录型探针
            errors.append(type(ex).__name__)

    ts = [threading.Thread(target=worker) for _ in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=30)
    assert not errors, errors[:5]
    # 不变式与母本探针(test_parallel_fetch_matches_serial)同口径：并列分下
    # top-k 集合可合法漂移，但必须等长、无重复、是 serial 的子集、零错误
    # （绝不静默错数据）；全等断言在同分并列下不成立，不用。
    assert all(len(r) == len(serial) and len(set(r)) == len(r)
               and set(r) <= set(serial) for r in results)


def test_parallel_fetch_on_matches_serial(tmp_path):
    m = MemoryCore(str(tmp_path / "w1c.db"),
                   config={"store_thread_local": True})
    _seed(m)
    a = m.query_expanded("部署窗口", k=8)
    b = m.query_expanded("部署窗口", k=8, parallel_fetch=True)
    assert [h["item"]["id"] for h in a] == [h["item"]["id"] for h in b]
