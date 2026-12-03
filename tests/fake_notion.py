"""테스트용 가짜 Notion 서버: notion_api.Notion.req 를 메모리 라우터로 바꾼다."""

from __future__ import annotations

import copy
import itertools
import re

from notion_api import Notion, norm_id

_ids = itertools.count(1)


def new_id() -> str:
    return f"{next(_ids):032x}"


def _fill_plain(obj):
    if isinstance(obj, dict):
        if obj.get("type") == "text" and "text" in obj:
            obj.setdefault("plain_text", obj["text"]["content"])
            obj.setdefault("annotations", {}).setdefault("color", "default")
        for v in obj.values():
            _fill_plain(v)
    elif isinstance(obj, list):
        for v in obj:
            _fill_plain(v)


class FakeNotion(Notion):
    def __init__(self, drop_props_on_create: bool = True):
        super().__init__("fake")
        self.blocks: dict[str, dict] = {}
        self.kids: dict[str, list[str]] = {}
        self.dbs: dict[str, dict] = {}
        self.rows: dict[str, dict] = {}
        self.writes: list[tuple] = []
        self.drop_props_on_create = drop_props_on_create

    # ---- 구성 도우미 ----
    def add_page(self) -> str:
        pid = new_id()
        self.kids[pid] = []
        return pid

    def add_block(self, parent: str, block: dict) -> str:
        b = copy.deepcopy(block)
        bid = new_id()
        children = None
        t = b["type"]
        if t == "table":
            children = b["table"].pop("children", [])
        b.update({"id": bid, "object": "block"})
        _fill_plain(b)
        self.blocks[bid] = b
        self.kids.setdefault(bid, [])
        self.kids.setdefault(parent, []).append(bid)
        for c in children or []:
            self.add_block(bid, c)
        return bid

    def add_db(self, parent: str, title: str, props: dict) -> str:
        bid = new_id()
        self.blocks[bid] = {"id": bid, "type": "child_database", "child_database": {"title": title}}
        self.kids[parent].append(bid)
        self.kids[bid] = []
        self.dbs[bid] = {"id": bid, "title": title, "properties": copy.deepcopy(props)}
        return bid

    def add_child_page(self, parent: str, title: str) -> str:
        bid = new_id()
        self.blocks[bid] = {"id": bid, "type": "child_page", "child_page": {"title": title}}
        self.kids[parent].append(bid)
        self.kids[bid] = []
        return bid

    def add_row(self, db: str, props: dict, created: str = "2026-01-01T00:00:00Z") -> str:
        rid = new_id()
        p = copy.deepcopy(props)
        _fill_plain(p)
        self.rows[rid] = {"id": rid, "parent": {"database_id": db}, "properties": p,
                          "created_time": created, "archived": False}
        return rid

    # ---- 라우터 ----
    def req(self, method, path, body=None):
        path = path.split("?")[0]
        if method != "GET" and not path.endswith("/query"):
            self.writes.append((method, path))
        m = re.fullmatch(r"/blocks/(\w+)/children", path)
        if m and method == "GET":
            return {"results": [copy.deepcopy(self.blocks[i]) for i in self.kids[m[1]]], "has_more": False}
        if m and method == "PATCH":
            parent = m[1]
            after = body.get("after")
            new_ids = []
            for c in body["children"]:
                new_ids.append(self.add_block(parent, c))
            if after:
                lst = self.kids[parent]
                for i in new_ids:
                    lst.remove(i)
                pos = lst.index(after) + 1
                lst[pos:pos] = new_ids
            return {"results": [copy.deepcopy(self.blocks[i]) for i in new_ids]}
        m = re.fullmatch(r"/blocks/(\w+)", path)
        if m and method == "PATCH":
            b = self.blocks[m[1]]
            upd = copy.deepcopy(body)
            _fill_plain(upd)
            for k, v in upd.items():
                b[k].update(v)
            return b
        if m and method == "DELETE":
            for lst in self.kids.values():
                if m[1] in lst:
                    lst.remove(m[1])
            return {}
        m = re.fullmatch(r"/databases/(\w+)/query", path)
        if m:
            rs = [r for r in self.rows.values() if r["parent"]["database_id"] == m[1] and not r["archived"]]
            return {"results": copy.deepcopy(rs), "has_more": False}
        m = re.fullmatch(r"/databases/(\w+)", path)
        if m and method == "GET":
            return copy.deepcopy(self.dbs[m[1]])
        if m and method == "PATCH":
            props = self.dbs[m[1]]["properties"]
            for name, spec in body["properties"].items():
                if name in props and "name" in spec:
                    props[spec["name"]] = props.pop(name)
                else:
                    t = next(iter(spec))
                    props[name] = {"type": t, t: spec[t]}
            return copy.deepcopy(self.dbs[m[1]])
        if path == "/databases" and method == "POST":
            parent = body["parent"]["page_id"]
            props = body["properties"]
            if self.drop_props_on_create:  # 열이 빠진 채 만들어지는 상황 흉내
                props = {k: v for k, v in props.items() if "title" in v}
            norm = {k: {"type": next(iter(v)), **v} for k, v in props.items()}
            title = body["title"][0]["text"]["content"]
            did = self.add_db(parent, title, norm)
            return {"id": did}
        if path == "/pages" and method == "POST":
            db = body["parent"]["database_id"]
            return {"id": self.add_row(db, self._typed(db, body["properties"]))}
        m = re.fullmatch(r"/pages/(\w+)", path)
        if m and method == "PATCH":
            r = self.rows[m[1]]
            if "archived" in body:
                r["archived"] = body["archived"]
            if "properties" in body:
                r["properties"].update(self._typed(r["parent"]["database_id"], body["properties"]))
            return r
        raise AssertionError(f"처리하지 않은 요청: {method} {path}")

    def _typed(self, db, props):
        out = {}
        schema = self.dbs[db]["properties"]
        for k, v in props.items():
            assert k in schema, f"없는 열에 쓰기: {k}"
            t = next(iter(v))
            val = copy.deepcopy(v[t])
            out[k] = {"type": t, t: val}
        _fill_plain(out)
        return out
