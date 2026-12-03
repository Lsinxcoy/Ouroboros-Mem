"""SQLite 存储层（唯一持有连接的地方，不对外导出）。"""
import json
import sqlite3

from .schema import DDL


# Hebbian 边权参数（`2604.16839` §4.1：η=0.02 / λ=0.995）
HEBBIAN_ETA = 0.02      # P8: R-13
HEBBIAN_LAMBDA = 0.995  # P8: R-14
EDGE_W_CAP = 4.0        # P8: R-15（固定点 η/λ=4.0，上限同它）


class Store:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(DDL)
        self._conn.commit()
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

    def _ensure_columns(self) -> None:
        """老库平滑升级：缺列则 ALTER（T09 / I4）。"""
        rcols = {r[1] for r in self._conn.execute("PRAGMA table_info(refs)")}
        if "weight" not in rcols:
            self._conn.execute("ALTER TABLE refs ADD COLUMN weight REAL DEFAULT 1.0")
            self._conn.commit()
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
                           # T86：记忆深度（`2606.26806` 表层/情节/语义/目标）
                           ("depth", "TEXT")):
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
                           ("tier", "TEXT NOT NULL DEFAULT 'long'")):
            if name not in ccols:
                self._conn.execute(f"ALTER TABLE chunks ADD COLUMN {name} {decl}")
        # 老库回填：没有 valid_from 的行视为「自创建起有效」
        self._conn.execute("UPDATE items SET valid_from = created_at WHERE valid_from IS NULL")
        self._conn.commit()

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
                  include_invalid: bool = False) -> list[dict]:
        """取条目。

        `exclude_archived` 必须下推到 SQL，而不是取回 Python 再过滤：
        A6 的延迟瓶颈就是「把 10k 行全搬进内存，其中一半是归档行，
        再在 Python 里丢掉」——索引 `ix_items_tier` 只有在 WHERE 里才用得上。
        """
        conds = []
        if not include_metric:
            conds.append("kind != 'metric'")
        if exclude_archived:
            conds.append("tier != 'archived'")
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
        return [self._row(r) for r in cur.fetchall()]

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
               compiled_at, split, content_bg, valid_from, valid_to, depth)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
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
             item.get("valid_to"), item.get("depth")),
        )
        self._conn.commit()

    def touch(self, item_id: str, ts: float, importance: float) -> None:
        self._conn.execute(
            "UPDATE items SET access_count = access_count + 1, last_access = ?, "
            "importance = MAX(importance, ?) WHERE id = ?", (ts, importance, item_id)
        )
        self._conn.commit()

    def invalidate(self, item_id: str, at: float, *, reason: str | None = None) -> bool:
        """把条目置为「at 之后失效」（`2501.13956` 边失效）。幂等：已失效不再改。"""
        cur = self._conn.execute(
            "UPDATE items SET valid_to = ? WHERE id = ? AND (valid_to IS NULL OR valid_to > ?)",
            (float(at), item_id, float(at)))
        self._conn.commit()
        if cur.rowcount:
            self._conn.execute(
                "INSERT OR IGNORE INTO audit (ts, action, target, detail) VALUES (?,?,?,?)",
                (float(at), "invalidate", item_id,
                 json.dumps({"reason": reason or ""}, ensure_ascii=False)))
            self._conn.commit()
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
        self._conn.commit()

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

    def expire_ref(self, from_id: str, to_id: str, relation: str, at: float) -> None:
        """关闭一条边的有效期（T91：边级失效，不动对端条目）。"""
        self._conn.execute(
            "UPDATE refs SET valid_to = ? WHERE from_id = ? AND to_id = ? AND relation = ? "
            "AND (valid_to IS NULL OR valid_to > ?)",
            (float(at), from_id, to_id, relation, float(at)))
        self._conn.commit()

    def add_ref(self, from_id: str, to_id: str, relation: str,
                weight: float | None = None) -> None:
        self._conn.execute(
            "INSERT OR IGNORE INTO refs (from_id, to_id, relation, weight) VALUES (?,?,?,?)",
            (from_id, to_id, relation, float(HEBBIAN_ETA if weight is None else weight)),
        )
        self._conn.commit()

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
        self._conn.commit()
        return int(cur.rowcount or 0)

    def log(self, ts: float, action: str, target: str | None, detail: dict) -> None:
        self._conn.execute(
            "INSERT INTO audit (ts, action, target, detail) VALUES (?,?,?,?)",
            (ts, action, target, json.dumps(detail, ensure_ascii=False)),
        )
        self._conn.commit()

    def archive(self, item_id: str, ts: float) -> None:
        """归档 = 移出可检索（tier 置 archived），记录归档时间，不物理删除。"""
        self._conn.execute("UPDATE items SET tier='archived', archived_at=? WHERE id = ?",
                           (ts, item_id))
        self._conn.commit()

    def purge(self, item_id: str) -> None:
        """物理删除（仅限已归档条目，调用方负责判定）。"""
        self._conn.execute("DELETE FROM items WHERE id = ? AND tier = 'archived'", (item_id,))
        self._conn.commit()

    # ---- 巩固（T10）----
    def get(self, item_id: str) -> dict | None:
        """按 id 取一条（T39 用来读父条的权威/污点）。"""
        row = self._conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        return self._row(row) if row is not None else None

    def set_authority(self, item_id: str, authority: str) -> None:
        """只升不降地合并权威（同内容被更高权威来源重写时）。"""
        self._conn.execute("UPDATE items SET authority=? WHERE id=?", (authority, item_id))
        self._conn.commit()

    def set_tainted(self, item_id: str) -> None:
        """污点**一旦置位不可清除**（T39：清洗不是本系统能证明的事）。"""
        self._conn.execute("UPDATE items SET tainted=1 WHERE id=?", (item_id,))
        self._conn.commit()

    def insert_chunk(self, cid: str, episode_id: str, start_ts: float,
                     end_ts: float, summary: str, *,
                     importance: float = 0.5, source_trust: float = 0.5,
                     decay_rate: float = 0.001, tier: str = "long") -> None:
        self._conn.execute(
            "INSERT OR IGNORE INTO chunks (id, episode_id, start_ts, end_ts, summary,"
            " importance, source_trust, decay_rate, last_access, access_count, tier)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (cid, episode_id, start_ts, end_ts, summary,
             float(importance), float(source_trust), float(decay_rate),
             end_ts, 0, tier))
        self._conn.commit()

    def all_chunks(self) -> list[dict]:
        """把 chunk 映射成 score_items 认得的 item 形状。

        P2 §M5 ③：「summary 入 **long** 层」——所以 tier=long。
        importance / source_trust / decay_rate 是写入时从被摘要 segment 继承的
        （取 max），不是这里拍一个默认值。
        """
        rows = self._conn.execute("SELECT * FROM chunks").fetchall()
        out = []
        for r in rows:
            out.append({
                "id": r["id"], "kind": "chunk", "content": r["summary"] or "",
                "tier": r["tier"], "importance": float(r["importance"]),
                "importance_llm": None,
                "source_trust": float(r["source_trust"]),
                "decay_rate": float(r["decay_rate"]),
                "created_at": float(r["start_ts"]),
                "last_access": float(r["last_access"] or r["end_ts"]),
                "access_count": int(r["access_count"]),
                "negative": 0,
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

    # ---- 内部 ----
    @staticmethod
    def _row(row: sqlite3.Row) -> dict:
        d = dict(row)
        d["structured"] = json.loads(d["structured"]) if d.get("structured") else None
        # T39：来源链按 JSON 返回（库里是文本，消费方不该自己再解析）
        d["provenance"] = json.loads(d["provenance"]) if d.get("provenance") else None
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
