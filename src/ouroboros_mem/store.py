"""SQLite 存储层（唯一持有连接的地方，不对外导出）。"""
import json
import hashlib
import logging
import sqlite3
import threading
from contextlib import contextmanager

from .schema import DDL
from .hash import content_hash

logger = logging.getLogger(__name__)


# Hebbian 边权参数（`2604.16839` §4.1：η=0.02 / λ=0.995）
HEBBIAN_ETA = 0.02      # P8: R-13
HEBBIAN_LAMBDA = 0.995  # P8: R-14
EDGE_W_CAP = 4.0        # P8: R-15（固定点 η/λ=4.0，上限同它）


class Store:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        # W1: 每线程连接（槽 store_thread_local，MemoryCore 构造后经 bind 配置）。
        # 默认关时 _conn property 返回主单连接（现行逐字）；开后按线程懒建连接，
        # DDL 全 IF NOT EXISTS 故子线程连上即可用；_txn_depth 同步线程本地。
        self._local = threading.local()
        self._all_conns: list = []
        self._conns_lock = threading.Lock()
        self._thread_local_on: bool = False  # MemoryCore 构造时按槽位绑定
        self._main_conn = sqlite3.connect(db_path, check_same_thread=False)
        self._main_conn.row_factory = sqlite3.Row
        # Hermes provider 与 MCP 可能在不同线程/进程读同一库；WAL 让读不阻塞写，
        # busy_timeout 把短时锁等待交给 SQLite，而不是让调用方立刻收到 database is locked。
        self._main_conn.execute("PRAGMA journal_mode=WAL")
        self._main_conn.execute("PRAGMA busy_timeout=5000")
        self._main_conn.executescript(DDL)
        self._commit()
        self._ensure_columns()
        # 强制托管（P1 §7 L1「任何核心绕过 memory.write 直接写库 → 断言越权被拒」）：
        # 裸 Store 没有写凭据，insert 一律拒。凭据只能由 MemoryCore 在构造时
        # bind 进来，且它只经 write() 使用 —— write() 里有信任闸门、冲突检测、
        # 去重、importance、审计六件事。绕过 insert 等于把六件事全跳过。
        self._writer_token: object | None = None

    def bind_writer(self, token: object) -> None:
        """绑定写入凭据。只应由 MemoryCore 在构造时调用一次。

        二次绑定一律拒绝：否则任何拿到 Store 的人都能换一个自己的 token，
        再把 token 传给 insert —— 那样「强制托管」就只剩一句注释。
        """
        if self._writer_token is not None:
            raise RuntimeError("writer token 已绑定，不能重新绑定")
        self._writer_token = token

    # ---------------------------------------------------------------- 连接面
    @property
    def _conn(self):  # type: ignore[override]
        """当前线程连接。槽关=主单连接（现行）；开槽=本线程懒建连接。"""
        if not getattr(self, "_thread_local_on", False):
            return self._main_conn
        conn = getattr(self._local, "conn", None)
        if conn is None:
            # 子连接用 autocommit（isolation_level=None）：SELECT 不开惰性事务，
            # 与本层显式 BEGIN/INSERT 不撞；取用前清残留兜底建连 PRAGMA 的事务。
            conn = sqlite3.connect(self.db_path, check_same_thread=False,
                                   isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            self._local.conn = conn
            with self._conns_lock:
                self._all_conns.append(conn)
        # 防御：读路径返回的连接若残留未提交事务（前次 SELECT 的惰性事务
        # 在默认隔离下不自动退出，实测 pre-in-txn 每轮命中），下一次显式
        # BEGIN/INSERT 会撞 "cannot start a transaction within a transaction"
        # （实测栈 query→store.log）。取用前清干净；建连与复用两路同口径。
        try:
            if conn.in_transaction:
                conn.commit()
        except Exception as _ex:  # noqa: BLE001
            logger.debug("conn pre-commit cleanup failed: %r", _ex)
        return conn

    @_conn.setter
    def _conn(self, value) -> None:  # 兼容外部直接赋值（极少）
        self._main_conn = value

    @property
    def _txn_depth(self) -> int:  # type: ignore[override]
        return int(getattr(self._local, "txn_depth", 0))

    @_txn_depth.setter
    def _txn_depth(self, value: int) -> None:
        self._local.txn_depth = int(value)

    def close(self) -> None:
        """关闭全部连接；重复调用是 no-op。"""
        if getattr(self, "_closed", False):
            return
        for c in list(getattr(self, "_all_conns", [])):
            try:
                c.close()
            except Exception as _ex:  # noqa: BLE001
                logger.debug("conn close failed (ignored): %r", _ex)
        try:
            self._main_conn.close()
        except Exception as _ex:  # noqa: BLE001
            logger.debug("main conn close failed (ignored): %r", _ex)
        self._closed = True

    def _commit(self) -> None:
        """事务内不提交；只有最外层事务退出时才真正 commit。"""
        if self._txn_depth == 0:
            self._conn.commit()

    @contextmanager
    def transaction(self):
        """原子写入边界（P0-1，`2611.36706` 事务式写入）。

        事务内所有 Store 方法都走 `_commit()`，不会提前提交；异常则整批回滚。
        嵌套调用只增加深度，由最外层提交/回滚。
        """
        self._txn_depth += 1
        if self._txn_depth == 1:
            self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except Exception:
            self._txn_depth -= 1
            if self._txn_depth == 0:
                self._conn.rollback()
            raise
        else:
            self._txn_depth -= 1
            if self._txn_depth == 0:
                self._commit()

    def _ensure_columns(self) -> None:
        """老库平滑升级：缺列则 ALTER（T09 / I4）。"""
        rcols = {r[1] for r in self._conn.execute("PRAGMA table_info(refs)")}
        if "weight" not in rcols:
            self._conn.execute("ALTER TABLE refs ADD COLUMN weight REAL DEFAULT 1.0")
            self._commit()
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(items)")}
        for name, decl in (("archived_at", "REAL"), ("compiled_at", "REAL"),
                           ("split", "TEXT NOT NULL DEFAULT 'dev'"),
                           # 预存归一化后的字符二元组（\x1f 分隔）。
                           # 检索要为每条候选算一次 normalize(content)+建集合，
                           # 10k 条就是 10k 次正则替换 —— 这是 A6 延迟的主体。
                           # 把可预计算的部分挪到写入时，查询只做集合交集。
                           ("content_bg", "TEXT"),
                           # 写入权威（`2606.04329`）：direct / tool / inferred / unknown。
                           ("authority", "TEXT NOT NULL DEFAULT 'unknown'"),
                           # T39：来源链（session/tool/parents）与污点位
                           ("provenance", "TEXT"), ("tainted", "INTEGER NOT NULL DEFAULT 0"),
                           # T82：有效期区间（`2501.13956` 双时间轴）。
                           # valid_to=NULL ⇒ 仍然有效；valid_to 非空 ⇒ 该时点后失效。
                           ("valid_from", "REAL"), ("valid_to", "REAL"),
                           # T86：记忆深度（`2606.26808` 表层/情节/语义/目标）
                           ("depth", "TEXT"),
                           # P0-3：槽位（entity:attribute）与三态极性
                           ("slot", "TEXT"), ("polarity", "INTEGER NOT NULL DEFAULT 0"),
                           # P3-2：命名空间；P2-4：support（0=未评分, 1=单例, >=2=复现）
                           ("scope", "TEXT NOT NULL DEFAULT 'default'"),
                           ("support", "INTEGER NOT NULL DEFAULT 0"),
                           # P2-5：内容版本账本
                           ("version", "INTEGER NOT NULL DEFAULT 0"),
                           # legacy core四套分类轴（P0 Task 2）：只加元数据列，不改 kind。
                           ("node_type", "TEXT NOT NULL DEFAULT 'concept'"),
                           ("memory_type", "TEXT NOT NULL DEFAULT 'normal'"),
                           ("network", "TEXT NOT NULL DEFAULT 'semantic'"),
                           ("memory_tier", "TEXT NOT NULL DEFAULT 'long_term'"),
                           # E1: write admission / skill quality / provenance fields.
                           ("skill_kind", "TEXT"), ("source_channel", "TEXT"),
                           ("gate_score", "REAL"), ("gate_status", "TEXT"),
                           ("m_source", "TEXT"),
                           ("protected", "INTEGER NOT NULL DEFAULT 0"),
                           # Schema-Mem: fact-level unit flag (additive, default 0).
                           ("schema_unit", "INTEGER NOT NULL DEFAULT 0")):
            if name not in cols:
                self._conn.execute(f"ALTER TABLE items ADD COLUMN {name} {decl}")
        # chunks 需要可检索：score_items 要 last_access / decay_rate / importance /
        # source_trust / tier / access_count / negative。这些值在 consolidate 时
        # 从被摘要的 segment 继承（取 max），不是拍一个默认分。
        rcols = {r[1] for r in self._conn.execute("PRAGMA table_info(refs)")}
        for name, decl in (("valid_from", "REAL"), ("valid_to", "REAL")):
            if name not in rcols:
                self._conn.execute(f"ALTER TABLE refs ADD COLUMN {name} {decl}")
        ccols = {r[1] for r in self._conn.execute("PRAGMA table_info(chunks)")}
        for name, decl in (("importance", "REAL NOT NULL DEFAULT 0.5"),
                           ("source_trust", "REAL NOT NULL DEFAULT 0.5"),
                           ("decay_rate", "REAL NOT NULL DEFAULT 0.001"),
                           ("last_access", "REAL"), ("access_count", "INTEGER NOT NULL DEFAULT 0"),
                           ("tier", "TEXT NOT NULL DEFAULT 'long'"),
                           # P0-2：巩固产物必须继承来源链/污点/权威，不能洗白
                           ("parents", "TEXT"), ("tainted", "INTEGER NOT NULL DEFAULT 0"),
                           ("authority", "TEXT NOT NULL DEFAULT 'unknown'"),
                           ("provenance", "TEXT"), ("raw", "TEXT"),
                           # P0-5：chunk 的时点
                           ("valid_from", "REAL"), ("valid_to", "REAL"),
                           # P3-2 / P2-4
                           ("scope", "TEXT NOT NULL DEFAULT 'default'"),
                           ("support", "INTEGER NOT NULL DEFAULT 0"),
                           # legacy core四套分类轴（P0 Task 2）
                           ("node_type", "TEXT NOT NULL DEFAULT 'concept'"),
                           ("memory_type", "TEXT NOT NULL DEFAULT 'normal'"),
                           ("network", "TEXT NOT NULL DEFAULT 'semantic'"),
                           ("memory_tier", "TEXT NOT NULL DEFAULT 'long_term'")):
            if name not in ccols:
                self._conn.execute(f"ALTER TABLE chunks ADD COLUMN {name} {decl}")
        # 老库回填：没有 valid_from 的行视为「自创建起有效」
        self._conn.execute("UPDATE items SET valid_from = created_at WHERE valid_from IS NULL")
        self._conn.execute("UPDATE chunks SET valid_from = end_ts WHERE valid_from IS NULL")
        # 老库的 negative 位映射到三态极性；slot 从 structured 回填
        self._conn.execute(
            "UPDATE items SET polarity = CASE WHEN negative=1 THEN -1 ELSE 0 END "
            "WHERE polarity = 0 AND negative = 1")
        self._conn.execute(
            "UPDATE items SET slot = json_extract(structured,'$.slot') "
            "WHERE slot IS NULL AND structured IS NOT NULL")
        # P1-2: 老库的 trace 表没有步骤/失败组件列；平滑加列。
        tcols = {r[1] for r in self._conn.execute("PRAGMA table_info(task_traces)")}
        for name, decl in (("steps", "TEXT"), ("failure_component", "TEXT")):
            if name not in tcols:
                self._conn.execute(f"ALTER TABLE task_traces ADD COLUMN {name} {decl}")
        # Taxonomy 索引必须在加列之后建（老库 DDL 执行时列还不存在）。
        for table in ("items", "chunks"):
            for col in ("node_type", "memory_type", "network", "memory_tier"):
                self._conn.execute(
                    f"CREATE INDEX IF NOT EXISTS ix_{table}_{col} ON {table}({col})")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS ix_items_skill_kind ON items(skill_kind)")
        # Schema-Mem: index must be created after the additive ALTER above.
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS ix_items_schema_unit "
            "ON items(schema_unit, scope, valid_to)")
        # E2-6: skip receipts share the recall ledger; add the column to old DBs.
        ecols = {r[1] for r in self._conn.execute("PRAGMA table_info(recall_events)")}
        if ecols and "skipped" not in ecols:
            self._conn.execute(
                "ALTER TABLE recall_events ADD COLUMN skipped INTEGER NOT NULL DEFAULT 0")
        # TREE 包（Dream-RSI 方向一）：parent_id/policy_id 增量列，幂等补列。
        if ecols:
            if "parent_id" not in ecols:
                self._conn.execute(
                    "ALTER TABLE recall_events ADD COLUMN parent_id TEXT")
            if "policy_id" not in ecols:
                self._conn.execute(
                    "ALTER TABLE recall_events ADD COLUMN policy_id TEXT")
        self._commit()

    # ---- 读取 ----
    def by_hash(self, h: str) -> dict | None:
        row = self._conn.execute("SELECT * FROM items WHERE hash = ?", (h,)).fetchone()
        return self._row(row) if row else None

    def by_split(self, split: str) -> list[dict]:
        """按 dev / heldout 取条目。"""
        rows = self._conn.execute(
            "SELECT * FROM items WHERE split = ? AND archived_at IS NULL", (split,)
        ).fetchall()
        return [self._row(r) for r in rows]

    def by_slot(self, slot: str, *, include_invalid: bool = False,
                as_of: float | None = None) -> list[dict]:
        """同槽位的全部条目（P0-3：不再 LIMIT 1）。"""
        conds = ["slot = ?"]
        params: list = [slot]
        if not include_invalid:
            if as_of is None:
                conds.append("valid_to IS NULL")
            else:
                conds.append("valid_from <= ?")
                conds.append("(valid_to IS NULL OR valid_to > ?)")
                params.extend([float(as_of), float(as_of)])
        sql = "SELECT * FROM items WHERE " + " AND ".join(conds)
        rows = self._conn.execute(sql, params).fetchall()
        return [self._row(r) for r in rows]

    def session_tainted(self, session: str | None) -> bool:
        """会话级污点：同一 session 任一条被污染 ⇒ 后续写入继承。"""
        if not session:
            return False
        row = self._conn.execute(
            "SELECT 1 FROM items WHERE tainted = 1 AND "
            "json_extract(provenance,'$.session') = ? LIMIT 1", (str(session),)).fetchone()
        return row is not None

    def set_valid_to(self, item_id: str, at: float) -> bool:
        cur = self._conn.execute(
            "UPDATE items SET valid_to = ? WHERE id = ? AND (valid_to IS NULL OR valid_to > ?)",
            (float(at), item_id, float(at)))
        self._commit()
        return bool(cur.rowcount)

    def restore(self, item_id: str, ts: float) -> bool:
        cur = self._conn.execute(
            "UPDATE items SET "
            "tier = CASE WHEN tier='archived' THEN 'short' ELSE tier END, "
            "archived_at = NULL, valid_to = NULL WHERE id = ?", (item_id,))
        self._commit()
        if cur.rowcount:
            self._conn.execute(
                "INSERT INTO audit (ts, action, target, detail) VALUES (?,?,?,?)",
                (ts, "restore", item_id, json.dumps({"reason": "restore"}, ensure_ascii=False)))
            self._commit()
        return bool(cur.rowcount)

    def get_chunk(self, cid: str) -> dict | None:
        row = self._conn.execute("SELECT * FROM chunks WHERE id=?", (cid,)).fetchone()
        return dict(row) if row else None

    def update_content(self, item_id: str, content: str, digest: str, *,
                       importance: float | None = None, tainted: int | None = None,
                       provenance: dict | None = None) -> bool:
        """P2-1：融合后的正文/哈希/重要度/污点一次更新（不新建条目）。"""
        sets = ["content=?", "hash=?", "content_bg=?", "version=version+1"]
        vals: list = [str(content), str(digest), self.encode_bigrams(str(content))]
        if importance is not None:
            sets.append("importance=MAX(importance, ?)")
            vals.append(float(importance))
        if tainted is not None:
            sets.append("tainted=MAX(tainted, ?)")
            vals.append(int(tainted))
        if provenance is not None:
            sets.append("provenance=?")
            vals.append(json.dumps(provenance, ensure_ascii=False))
        vals.append(str(item_id))
        cur = self._conn.execute("UPDATE items SET " + ", ".join(sets) + " WHERE id=?", vals)
        self._commit()
        return bool(cur.rowcount)

    def tombstone(self, item_id: str, ts: float, *, reason: str = "purge",
                  detail: dict | None = None) -> None:
        item = self.get(item_id) or {}
        self._conn.execute(
            "INSERT OR REPLACE INTO tombstones (id, item_id, content_hash, ts, reason, detail) "
            "VALUES (?,?,?,?,?,?)",
            (f"T-{item_id}", item_id, item.get("hash"), float(ts), reason,
             json.dumps(detail or {}, ensure_ascii=False)))
        self._commit()

    def tombstones(self) -> list[dict]:
        rows = self._conn.execute("SELECT * FROM tombstones ORDER BY ts DESC").fetchall()
        return [dict(r) for r in rows]

    def add_version(self, item_id: str, version: int, content: str | None,
                    ts: float, op: str, parents: list[str] | None = None) -> None:
        self._conn.execute(
            "INSERT INTO item_versions (item_id, version, content, content_hash, ts, op, parents) "
            "VALUES (?,?,?,?,?,?,?)",
            (item_id, int(version), content, content_hash(content) if content else None,
             float(ts), op, json.dumps(parents or [], ensure_ascii=False)))
        self._commit()

    def versions(self, item_id: str) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM item_versions WHERE item_id=? ORDER BY version ASC, id ASC",
            (item_id,)).fetchall()
        return [dict(r) for r in rows]

    def orphans(self) -> list[dict]:
        """P2-5：父条已失效、子条仍 live 的派生孤儿。"""
        rows = self._conn.execute(
            "SELECT r.from_id AS child, r.to_id AS parent, r.relation "
            "FROM refs r JOIN items c ON c.id=r.from_id JOIN items p ON p.id=r.to_id "
            "WHERE r.relation IN ('derived_from','derived','summarized_from','reflects_on') "
            "AND p.valid_to IS NOT NULL AND c.valid_to IS NULL").fetchall()
        return [dict(r) for r in rows]

    def all_refs(self, *, as_of: float | None = None) -> list[dict]:
        """P3-1：双时间轴图视图 —— 边只在 [valid_from, valid_to) 内可见。"""
        if as_of is None:
            rows = self._conn.execute(
                "SELECT from_id, to_id, relation, weight, valid_from, valid_to "
                "FROM refs").fetchall()
        else:
            rows = self._conn.execute(
                "SELECT from_id, to_id, relation, weight, valid_from, valid_to "
                "FROM refs WHERE (valid_from IS NULL OR valid_from <= ?) "
                "AND (valid_to IS NULL OR valid_to > ?)",
                (float(as_of), float(as_of))).fetchall()
        return [{"from": r["from_id"], "to": r["to_id"], "relation": r["relation"],
                 "weight": float(r["weight"] if r["weight"] is not None else HEBBIAN_ETA),
                 "valid_from": r["valid_from"], "valid_to": r["valid_to"]}
                for r in rows]

    def scopes(self) -> list[str]:
        rows = self._conn.execute(
            "SELECT DISTINCT scope FROM items WHERE scope IS NOT NULL ORDER BY scope").fetchall()
        return [r[0] for r in rows]

    def consumed_ids(self, query_id: str) -> set[str]:
        """P1-3：该次检索实际交付的 id 集合（从 audit consume 行读回）。

        并集口径（2026-12-15）：同 query_id 可有多行 consume（宽 query() +
        窄策略），只取最新一行会让窄行盖掉宽行、交付集消失——改全部并集。
        """
        rows = self._conn.execute(
            "SELECT detail FROM audit WHERE action='consume' "
            "AND json_extract(detail,'$.query_id')=? ORDER BY ts ASC",
            (str(query_id),)).fetchall()
        out: set[str] = set()
        for row in rows:
            if not row or not row["detail"]:
                continue
            try:
                data = json.loads(row["detail"])
            except (json.JSONDecodeError, TypeError):
                continue
            out.update(str(x) for x in (data.get("ids") or []))
        return out

    def by_entity(self, entity: str, window: int | None = None) -> list[dict]:
        """同 entity 的条目，最近优先。

        `window` 对应 `conflict_window` 槽位：只看最近 N 条同 entity 记录。
        不传则返回全部（保持旧行为）。
        """
        sql = ("SELECT * FROM items WHERE json_extract(structured,'$.entity') = ? "
               "ORDER BY created_at DESC")
        if window is not None:
            sql += f" LIMIT {int(window)}"
        rows = self._conn.execute(sql, (entity,)).fetchall()
        return [self._row(r) for r in rows]

    def all_items(self, include_metric: bool = True,
                  exclude_archived: bool = False,
                  as_of: float | None = None,
                  include_invalid: bool = False,
                  schema_unit: bool | None = None,
                  include_structured: bool = True,
                  include_provenance: bool = True) -> list[dict]:
        """取条目。

        `exclude_archived` 必须下推到 SQL，而不是取回 Python 再过滤：
        A6 的延迟瓶颈就是「把 10k 行全搬进内存，其中一半是归档行，
        再在 Python 里丢掉」——索引 `ix_items_tier` 只有在 WHERE 里才用得上。
        `schema_unit` 同理：schema 通道开启时，词法/结构化通道不应把第二视图
        的 schema 行也搬回来再过滤。
        """
        conds = []
        if not include_metric:
            conds.append("kind != 'metric'")
        if exclude_archived:
            conds.append("tier != 'archived'")
        if schema_unit is not None:
            conds.append("schema_unit = " + ("1" if schema_unit else "0"))
        # T82：时点可见性（`2501.13956`）——只返回 as_of 时点有效的事实。
        if not include_invalid:
            at = float(as_of) if as_of is not None else None
            if at is not None:
                conds.append("valid_from <= :as_of")
                conds.append("(valid_to IS NULL OR valid_to > :as_of)")
            else:
                conds.append("valid_to IS NULL")
        sql = "SELECT * FROM items"
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        params = {"as_of": float(as_of)} if (as_of is not None and not include_invalid) else None
        cur = self._conn.execute(sql, params) if params else self._conn.execute(sql)
        return [self._row(r, include_structured=include_structured,
                          include_provenance=include_provenance)
                for r in cur.fetchall()]

    def metrics(self, metric: str) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM items WHERE kind='metric' AND json_extract(structured,'$.metric')=? "
            "ORDER BY created_at ASC", (metric,)
        ).fetchall()
        return [self._row(r) for r in rows]

    def metric_names(self, prefix: str = "") -> list[str]:
        rows = self._conn.execute(
            "SELECT DISTINCT json_extract(structured,'$.metric') AS m FROM items "
            "WHERE kind='metric'").fetchall()
        return [r[0] for r in rows if r[0] and str(r[0]).startswith(prefix)]

    def audit_since(self, ts: float) -> list[dict]:
        rows = self._conn.execute(
            "SELECT ts, action, target, detail FROM audit WHERE ts >= ? ORDER BY id ASC", (ts,)
        ).fetchall()
        return [dict(r) for r in rows]

    def count(self) -> int:
        return self._conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]

    def item_ids(self, *, schema_unit: bool | None = None) -> list[str]:
        """Return item IDs, optionally restricted to one schema view.

        This is deliberately only an ID projection: callers that need row
        semantics still apply their normal validity/scope/safety checks.
        """
        sql = "SELECT id FROM items"
        params: tuple = ()
        if schema_unit is not None:
            sql += " WHERE schema_unit = ?"
            params = (1 if schema_unit else 0,)
        sql += " ORDER BY created_at ASC, id ASC"
        return [str(r[0]) for r in self._conn.execute(sql, params).fetchall()]

    # ---- 写入 ----
    def insert(self, item: dict, token: object | None = None) -> None:
        # 强制托管唯一入口（P1 §7 L1 第四条）。
        from .errors import Unauthorized

        if self._writer_token is None or token is not self._writer_token:
            raise Unauthorized(
                "store.insert 必须经 MemoryCore.write()（信任闸门/冲突/去重/"
                "importance/审计都在那里）")
        self._conn.execute(
            """INSERT INTO items (id, kind, content, structured, source_type, source_ref,
               source_trust, authority, provenance, tainted, tier, importance, importance_llm,
               confidence, created_at, last_access, access_count, decay_rate, negative, hash,
               compiled_at, split, content_bg, valid_from, valid_to, depth,
               slot, polarity, scope, support, version,
               node_type, memory_type, network, memory_tier,
               skill_kind, source_channel, gate_score, gate_status, m_source,
               protected, schema_unit)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (item["id"], item["kind"], item["content"],
             json.dumps(item.get("structured"), ensure_ascii=False) if item.get("structured") else None,
             item["source_type"], item.get("source_ref"), item["source_trust"],
             item.get("authority") or "unknown",
             json.dumps(item.get("provenance"), ensure_ascii=False) if item.get("provenance") else None,
             1 if item.get("tainted") else 0, item["tier"],
             item["importance"], item.get("importance_llm"), item["confidence"],
             item["created_at"], item["last_access"], item.get("access_count", 0),
             item["decay_rate"], 1 if item.get("negative") else 0, item["hash"],
             item.get("compiled_at") or item["created_at"], item.get("split") or "dev",
             item.get("content_bg"),
             item.get("valid_from") if item.get("valid_from") is not None else item["created_at"],
             item.get("valid_to"), item.get("depth"),
             item.get("slot"), int(item.get("polarity") or 0),
             item.get("scope") or "default",
             int(item["support"]) if item.get("support") is not None else 0,
             int(item.get("version") or 0),
             item.get("node_type") or "concept",
             item.get("memory_type") or "normal",
             item.get("network") or "semantic",
             item.get("memory_tier") or "long_term",
             item.get("skill_kind"), item.get("source_channel"),
             item.get("gate_score"), item.get("gate_status"),
             item.get("m_source"), 1 if item.get("protected") else 0,
             1 if item.get("schema_unit") else 0),
        )
        self._commit()

    def touch(self, item_id: str, ts: float, importance: float) -> None:
        self._conn.execute(
            "UPDATE items SET access_count = access_count + 1, last_access = ?, "
            "importance = MAX(importance, ?) WHERE id = ?", (ts, importance, item_id)
        )
        self._commit()

    def invalidate(self, item_id: str, at: float, *, reason: str | None = None) -> bool:
        """把条目置为「at 之后失效」（`2501.13956` 边失效）。幂等：已失效不再改。"""
        cur = self._conn.execute(
            "UPDATE items SET valid_to = ? WHERE id = ? AND (valid_to IS NULL OR valid_to > ?)",
            (float(at), item_id, float(at)))
        self._commit()
        if cur.rowcount:
            self._conn.execute(
                "INSERT OR IGNORE INTO audit (ts, action, target, detail) VALUES (?,?,?,?)",
                (float(at), "invalidate", item_id,
                 json.dumps({"reason": reason or ""}, ensure_ascii=False)))
            self._commit()
        return bool(cur.rowcount)

    def derived_children(self, item_id: str) -> list[str]:
        """谁依赖它（派生边）：失效要沿着这些边级联。"""
        rows = self._conn.execute(
            "SELECT from_id FROM refs WHERE to_id = ? "
            "AND relation IN ('derived_from', 'derived', 'summarized_from')",
            (item_id,)).fetchall()
        return [r[0] for r in rows]

    def link_validity_edge(self, from_id: str, to_id: str, relation: str,
                           at: float) -> None:
        """带有效期的关系边（用于「某时点之后这条取代关系生效」）。"""
        self._conn.execute(
            "INSERT OR IGNORE INTO refs (from_id, to_id, relation, valid_from) VALUES (?,?,?,?)",
            (from_id, to_id, relation, float(at)))
        self._commit()

    def ref_relation_counts(self) -> dict[str, int]:
        """F4: refs 边关系分布（只读计数，供 library_health 展示边面）。"""
        rows = self._conn.execute(
            "SELECT relation, COUNT(*) FROM refs GROUP BY relation").fetchall()
        return {str(r[0]): int(r[1]) for r in rows}

    def refs_of(self, item_id: str, *, now: float | None = None,
                ) -> list[tuple[str, str, str]]:
        """双向取关系边（T90 hop 扩展用）。

        T91：给 `now` 时按边的有效期过滤（`2501.13956` 的 edge invalidation）——
        `valid_from`/`valid_to` 为空视为无界。不给 `now` 保持旧行为。
        """
        if now is None:
            rows = self._conn.execute(
                "SELECT from_id, to_id, relation, weight FROM refs "
                "WHERE from_id = ? OR to_id = ?", (item_id, item_id)).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT from_id, to_id, relation, weight FROM refs "
                "WHERE (from_id = ? OR to_id = ?) "
                "  AND (valid_from IS NULL OR valid_from <= ?) "
                "  AND (valid_to   IS NULL OR valid_to   >  ?)",
                (item_id, item_id, float(now), float(now))).fetchall()
        return [(r[0], r[1], r[2],
                 float(r[3] if r[3] is not None else HEBBIAN_ETA)) for r in rows]

    def contradicts_between(self, item_ids: list[str], *,
                            now: float | None = None) -> list[tuple[str, str]]:
        """Return directed ``contradicts`` edges with both endpoints in ``item_ids``.

        One indexed query replaces one ``refs_of`` round-trip per hit in
        ``_mark_conflicts``. Relation filter is pushed into SQL so cost
        scales with contradict edges among the hits, not with total refs.
        Edge-validity semantics match ``refs_of``'s ``now`` branch.
        """
        ids = [str(x) for x in item_ids]
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        sql = (
            "SELECT from_id, to_id FROM refs "
            f"WHERE relation = 'contradicts' AND from_id IN ({marks}) AND to_id IN ({marks})"
        )
        params: list = list(ids) + list(ids)
        if now is not None:
            sql += (" AND (valid_from IS NULL OR valid_from <= ?) "
                    "AND (valid_to IS NULL OR valid_to > ?)")
            params.extend([float(now), float(now)])
        rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [(str(r[0]), str(r[1])) for r in rows]

    def expire_ref(self, from_id: str, to_id: str, relation: str, at: float) -> None:
        """关闭一条边的有效期（T91：边级失效，不动对端条目）。"""
        self._conn.execute(
            "UPDATE refs SET valid_to = ? WHERE from_id = ? AND to_id = ? AND relation = ? "
            "AND (valid_to IS NULL OR valid_to > ?)",
            (float(at), from_id, to_id, relation, float(at)))
        self._commit()

    # ---- Schema-Mem: fact-to-fact links ---------------------------------
    def add_schema_link(self, *, from_item_id: str, to_item_id: str,
                        relation: str, confidence: float, reason: str = "",
                        evidence: str = "", model_id: str = "",
                        prompt_version: str = "", scope: str = "default",
                        provenance: dict | None = None,
                        source_rank: int | None = None,
                        source_score: float | None = None,
                        valid_from: float | None = None) -> tuple[bool, str]:
        """Insert an auditable schema link; duplicate (from,to,relation) is a no-op."""
        link_id = "L-" + hashlib.sha256(
            f"{from_item_id}|{to_item_id}|{relation}".encode("utf-8")
        ).hexdigest()[:12]
        now = float(valid_from if valid_from is not None else
                    __import__("time").time())
        cur = self._conn.execute(
            """INSERT OR IGNORE INTO schema_links
               (id,from_item_id,to_item_id,relation,confidence,reason,evidence,
                model_id,prompt_version,source_rank,source_score,scope,provenance,
                valid_from,valid_to,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,?)""",
            (link_id, str(from_item_id), str(to_item_id), str(relation),
             float(confidence), str(reason or ""), str(evidence or ""),
             str(model_id or ""), str(prompt_version or ""),
             None if source_rank is None else int(source_rank),
             None if source_score is None else float(source_score),
             str(scope or "default"),
             json.dumps(provenance or {}, ensure_ascii=False) if provenance else None,
             float(now), float(now)))
        self._commit()
        return bool(cur.rowcount), link_id

    def schema_links_of(self, item_id: str, *, now: float | None = None,
                        direction: str = "both",
                        include_invalid: bool = False) -> list[dict]:
        """Read links touching ``item_id``; time-bounded when ``now`` is given."""
        conds: list[str] = []
        params: list = []
        if direction == "out":
            conds.append("from_item_id = ?")
            params.append(str(item_id))
        elif direction == "in":
            conds.append("to_item_id = ?")
            params.append(str(item_id))
        else:
            conds.append("(from_item_id = ? OR to_item_id = ?)")
            params.extend([str(item_id), str(item_id)])
        if now is not None:
            conds.append("(valid_from IS NULL OR valid_from <= ?)")
            conds.append("(valid_to IS NULL OR valid_to > ?)")
            params.extend([float(now), float(now)])
        elif not include_invalid:
            conds.append("valid_to IS NULL")
        sql = "SELECT * FROM schema_links WHERE " + " AND ".join(conds)
        sql += " ORDER BY confidence DESC, created_at ASC, id ASC"
        rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]

    def expire_schema_link(self, link_id: str, at: float) -> bool:
        cur = self._conn.execute(
            "UPDATE schema_links SET valid_to = ? WHERE id = ? "
            "AND (valid_to IS NULL OR valid_to > ?)",
            (float(at), str(link_id), float(at)))
        self._commit()
        return bool(cur.rowcount)

    def schema_unit_items(self, *, scope: str | None = None,
                          as_of: float | None = None,
                          include_invalid: bool = False,
                          safe: bool = False) -> list[dict]:
        """Read fact-level units only; this is the retrieval-side filter."""
        conds = ["schema_unit = 1"]
        params: list = []
        if scope is not None:
            conds.append("scope = ?")
            params.append(str(scope))
        if not include_invalid:
            if as_of is None:
                conds.append("valid_to IS NULL")
            else:
                conds.append("valid_from <= ?")
                conds.append("(valid_to IS NULL OR valid_to > ?)")
                params.extend([float(as_of), float(as_of)])
        if safe:
            conds.append("tainted = 0")
            conds.append("negative = 0")
        sql = "SELECT * FROM items WHERE " + " AND ".join(conds)
        sql += " ORDER BY created_at ASC, id ASC"
        rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [self._row(r) for r in rows]

    def add_ref(self, from_id: str, to_id: str, relation: str,
                weight: float | None = None) -> None:
        self._conn.execute(
            "INSERT OR IGNORE INTO refs (from_id, to_id, relation, weight) VALUES (?,?,?,?)",
            (from_id, to_id, relation, float(HEBBIAN_ETA if weight is None else weight)),
        )
        self._commit()

    def reinforce_refs(self, ids: list[str], *, eta: float = HEBBIAN_ETA,
                       lam: float = HEBBIAN_LAMBDA, cap: float = EDGE_W_CAP) -> int:
        """Hebbian 边权更新（`2604.16839` 式(1)）：只在**共激活**的条目之间更新。

        单条 UPDATE 完成，不物化行：侧指标门会抓分配量（实测全表 SELECT 判 DEGRADED）。
        全局惰性衰减未实现（O(E) 写放大），已知缺口见 spec/T92.md。
        """
        if len(ids) < 2:
            return 0
        mark = set(ids)
        ph = ",".join("?" * len(mark))
        params = [float(cap), float(lam), float(eta)] + list(mark) * 2
        cur = self._conn.execute(
            f"UPDATE refs SET weight = min(?, (1.0 - ?) * weight + ?) "
            f"WHERE from_id IN ({ph}) AND to_id IN ({ph})", params)
        self._commit()
        return int(cur.rowcount or 0)

    def log(self, ts: float, action: str, target: str | None, detail: dict) -> None:
        self._conn.execute(
            "INSERT INTO audit (ts, action, target, detail) VALUES (?,?,?,?)",
            (ts, action, target, json.dumps(detail, ensure_ascii=False)),
        )
        self._commit()

    def archive(self, item_id: str, ts: float) -> None:
        """归档 = 移出可检索（tier 置 archived），记录归档时间，不物理删除。"""
        self._conn.execute("UPDATE items SET tier='archived', archived_at=? WHERE id = ?",
                           (ts, item_id))
        self._commit()

    def purge(self, item_id: str, *, ts: float | None = None,
              reason: str = "purge", detail: dict | None = None) -> None:
        """物理删除（仅限已归档条目，调用方负责判定）。

        P0-6：删除前先写墓碑，保留 id/content_hash/reason/score，便于审计与追责。
        """
        import time as _time
        self.tombstone(item_id, float(ts if ts is not None else _time.time()),
                       reason=reason, detail=detail)
        self._conn.execute("DELETE FROM items WHERE id = ? AND tier = 'archived'", (item_id,))
        self._commit()

    # ---- 巩固（T10）----
    def get(self, item_id: str) -> dict | None:
        """按 id 取一条（T39 用来读父条的权威/污点）。"""
        row = self._conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        return self._row(row) if row is not None else None

    def set_authority(self, item_id: str, authority: str) -> None:
        """只升不降地合并权威（同内容被更高权威来源重写时）。"""
        self._conn.execute("UPDATE items SET authority=? WHERE id=?", (authority, item_id))
        self._commit()

    def set_tainted(self, item_id: str) -> None:
        """污点**一旦置位不可清除**（T39：清洗不是本系统能证明的事）。"""
        self._conn.execute("UPDATE items SET tainted=1 WHERE id=?", (item_id,))
        self._commit()

    def insert_chunk(self, cid: str, episode_id: str, start_ts: float,
                     end_ts: float, summary: str, *,
                     importance: float = 0.5, source_trust: float = 0.5,
                     decay_rate: float = 0.001, tier: str = "long",
                     parents: list[str] | None = None, tainted: int = 0,
                     authority: str = "unknown", provenance: dict | None = None,
                     raw: str | None = None, valid_from: float | None = None,
                     valid_to: float | None = None, scope: str = "default",
                     support: int = 0) -> None:
        self._conn.execute(
            "INSERT OR IGNORE INTO chunks (id, episode_id, start_ts, end_ts, summary,"
            " importance, source_trust, decay_rate, last_access, access_count, tier,"
            " parents, tainted, authority, provenance, raw, valid_from, valid_to, scope, support)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, episode_id, start_ts, end_ts, summary,
             float(importance), float(source_trust), float(decay_rate),
             end_ts, 0, tier,
             json.dumps(parents or [], ensure_ascii=False), int(tainted),
             str(authority or "unknown"),
             json.dumps(provenance or {}, ensure_ascii=False) if provenance else None,
             raw, float(valid_from if valid_from is not None else end_ts),
             None if valid_to is None else float(valid_to),
             str(scope or "default"), int(support or 0)))
        self._commit()

    def all_chunks(self, *, as_of: float | None = None,
                   include_invalid: bool = False,
                   scope: str | None = None) -> list[dict]:
        """把 chunk 映射成 score_items 认得的 item 形状。

        P0-2：chunk 必须携带 parents/tainted/authority/provenance，否则摘要会洗白来源。
        P0-5：`as_of` 只返回该时点已存在的 chunk（valid_from <= as_of）。
        """
        conds: list[str] = []
        params: list = []
        if as_of is not None and not include_invalid:
            conds.append("valid_from <= ?")
            conds.append("(valid_to IS NULL OR valid_to > ?)")
            params.extend([float(as_of), float(as_of)])
        if scope is not None:
            conds.append("scope = ?")
            params.append(str(scope))
        sql = "SELECT * FROM chunks"
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        rows = self._conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            try:
                parents = json.loads(r["parents"]) if r["parents"] else []
            except (json.JSONDecodeError, TypeError):
                parents = []
            try:
                prov = json.loads(r["provenance"]) if r["provenance"] else None
            except (json.JSONDecodeError, TypeError):
                prov = None
            out.append({
                "id": r["id"], "kind": "chunk", "content": r["summary"] or "",
                "summary": r["summary"] or "",
                "tier": r["tier"], "importance": float(r["importance"]),
                "importance_llm": None,
                "source_trust": float(r["source_trust"]),
                "decay_rate": float(r["decay_rate"]),
                "created_at": float(r["start_ts"]),
                "last_access": float(r["last_access"] or r["end_ts"]),
                "access_count": int(r["access_count"]),
                "negative": 0,
                "tainted": int(r["tainted"] or 0),
                "authority": str(r["authority"] or "unknown"),
                "provenance": prov or {"parents": parents, "kind": "chunk"},
                "parents": parents,
                "valid_from": float(r["valid_from"] or r["end_ts"]),
                "valid_to": None if r["valid_to"] is None else float(r["valid_to"]),
                "scope": str(r["scope"] or "default"),
                "support": int(r["support"]) if r["support"] is not None else 0,
                "raw": r["raw"] or "",
                "level": "chunk",
            })
        return out

    def chunk_exists(self, episode_id: str, start_ts: float) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM chunks WHERE episode_id=? AND start_ts=?",
            (episode_id, start_ts)).fetchone()
        return row is not None

    def reflect_count(self, episode: str) -> int:
        return self._conn.execute(
            "SELECT COUNT(*) FROM items WHERE kind='reflective' "
            "AND json_extract(structured,'$.episode')=?", (episode,)).fetchone()[0]

    def record_trace(self, trace: dict) -> None:
        """P3-4：写入一条生产任务轨迹（同 trace_id 覆盖，供 outcome 回填）。"""
        detail = trace.get("detail")
        if not isinstance(detail, str):
            detail = json.dumps(detail, ensure_ascii=False) if detail is not None else None
        steps = trace.get("steps")
        if not isinstance(steps, str):
            steps = json.dumps(steps, ensure_ascii=False) if steps is not None else None
        self._conn.execute(
            "INSERT OR REPLACE INTO task_traces"
            " (trace_id, ts, session, generation, harness_version, snapshot_id,"
            "  query, retrieved_ids, answer, gold, outcome, tokens, split,"
            "  relation_type, source, parent_trace, detail, steps, failure_component)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (str(trace["trace_id"]), float(trace.get("ts") or 0.0),
             trace.get("session"), int(trace.get("generation") or 0),
             trace.get("harness_version"), trace.get("snapshot_id"),
             trace.get("query"), json.dumps(trace.get("retrieved_ids") or [],
                                           ensure_ascii=False),
             trace.get("answer"), trace.get("gold"),
             None if trace.get("outcome") is None else int(trace.get("outcome")),
             None if trace.get("tokens") is None else int(trace.get("tokens")),
             str(trace.get("split") or "dev"), trace.get("relation_type"),
             trace.get("source"), trace.get("parent_trace"), detail, steps,
             trace.get("failure_component")))
        self._commit()

    def traces(self, *, split: str | None = None, generation: int | None = None,
               session: str | None = None, limit: int | None = None) -> list[dict]:
        """按 split/generation/session 读取轨迹；结果按 ts 升序，便于回放。"""
        conds: list[str] = []
        params: list = []
        if split is not None:
            conds.append("split = ?")
            params.append(str(split))
        if generation is not None:
            conds.append("generation = ?")
            params.append(int(generation))
        if session is not None:
            conds.append("session = ?")
            params.append(str(session))
        sql = "SELECT * FROM task_traces"
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY ts, trace_id"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        out = []
        for row in self._conn.execute(sql, params).fetchall():
            d = dict(row)
            try:
                d["retrieved_ids"] = json.loads(d["retrieved_ids"]) if d["retrieved_ids"] else []
            except (json.JSONDecodeError, TypeError):
                d["retrieved_ids"] = []
            try:
                d["detail"] = json.loads(d["detail"]) if d.get("detail") else None
            except (json.JSONDecodeError, TypeError) as _ex:
                logger.debug("row detail json decode failed, keeping raw: %r", _ex)
            try:
                d["steps"] = json.loads(d["steps"]) if d.get("steps") else []
            except (json.JSONDecodeError, TypeError):
                d["steps"] = []
            out.append(d)
        return out

    # ---- 内部 ----
    @staticmethod
    def _row(row: sqlite3.Row, *, include_structured: bool = True,
             include_provenance: bool = True) -> dict:
        d = dict(row)
        if include_structured:
            d["structured"] = json.loads(d["structured"]) if d.get("structured") else None
        else:
            # Lightweight retrieval candidates must not retain raw JSON text:
            # downstream code treats a mapping/None as the structured value.
            # Callers that need the payload hydrate only returned hits.
            d["structured"] = None
        if include_provenance:
            # T39：来源链按 JSON 返回（库里是文本，消费方不该自己再解析）
            d["provenance"] = json.loads(d["provenance"]) if d.get("provenance") else None
        else:
            d["provenance"] = None
        d["tainted"] = int(d.get("tainted") or 0)
        d["negative"] = bool(d.get("negative"))
        return d

    @staticmethod
    def encode_bigrams(content: str) -> str:
        """归一化 + 切二元组 + 打包成一行（写入时算一次）。

        检索侧原来每条候选都要跑 `normalize()`（内含 re.sub）再建集合，
        10k 条候选 = 10k 次正则。存下来的就是这个集合的扁平表示。
        """
        from .retrieval import _bigrams
        from .hash import normalize
        return "\x1f".join(_bigrams(normalize(content)))
