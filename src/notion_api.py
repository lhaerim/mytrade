"""Notion REST API 최소 클라이언트.

매매일기·매매일지 데이터베이스는 읽기 전용이다. 이 클라이언트는 쓰기 허용으로
등록한 데이터베이스(보유주식)에만 페이지 생성·수정·보관을 허용하고, 그 밖의
데이터베이스 행에 쓰려고 하면 예외를 낸다.
"""

from __future__ import annotations

import time

import requests

API = "https://api.notion.com/v1"
VERSION = "2022-06-28"
MAX_TEXT = 2000  # rich_text 한 덩어리 최대 길이


class ReadOnlyViolation(RuntimeError):
    pass


def norm_id(x: str) -> str:
    return x.replace("-", "").lower()


class Notion:
    def __init__(self, token: str, timeout: int = 30):
        self.s = requests.Session()
        self.s.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Notion-Version": VERSION,
                "Content-Type": "application/json",
            }
        )
        self.timeout = timeout
        self.writable_dbs: set[str] = set()

    # ---------- 공통 ----------
    def req(self, method: str, path: str, body: dict | None = None) -> dict:
        for attempt in range(6):
            r = self.s.request(method, API + path, json=body, timeout=self.timeout)
            if r.status_code == 429 or r.status_code >= 500:
                wait = float(r.headers.get("Retry-After", 2 ** attempt))
                time.sleep(min(wait, 30))
                continue
            if r.status_code >= 400:
                raise RuntimeError(f"Notion {method} {path} → {r.status_code}: {r.text[:500]}")
            return r.json()
        raise RuntimeError(f"Notion {method} {path}: 재시도 한도 초과")

    def _paginate(self, method: str, path: str, body: dict | None = None) -> list[dict]:
        out, cursor = [], None
        while True:
            if method == "GET":
                q = f"?page_size=100" + (f"&start_cursor={cursor}" if cursor else "")
                data = self.req("GET", path + q)
            else:
                b = dict(body or {}, page_size=100)
                if cursor:
                    b["start_cursor"] = cursor
                data = self.req(method, path, b)
            out += data.get("results", [])
            if not data.get("has_more"):
                return out
            cursor = data.get("next_cursor")

    # ---------- 블록 ----------
    def children(self, block_id: str) -> list[dict]:
        return self._paginate("GET", f"/blocks/{block_id}/children")

    def append(self, block_id: str, children: list[dict], after: str | None = None) -> list[dict]:
        results = []
        for i in range(0, len(children), 100):
            body = {"children": children[i : i + 100]}
            if after:
                body["after"] = after
            res = self.req("PATCH", f"/blocks/{block_id}/children", body).get("results", [])
            results += res
            # 다음 묶음은 방금 넣은 마지막 블록 뒤에 이어 붙인다
            if after and res:
                after = _last_top_level(res, children[i : i + 100])
        return results

    def update_block(self, block_id: str, payload: dict) -> dict:
        return self.req("PATCH", f"/blocks/{block_id}", payload)

    def delete_block(self, block_id: str) -> None:
        self.req("DELETE", f"/blocks/{block_id}")

    # ---------- 데이터베이스 ----------
    def query(self, db_id: str) -> list[dict]:
        return self._paginate("POST", f"/databases/{db_id}/query", {})

    def retrieve_db(self, db_id: str) -> dict:
        return self.req("GET", f"/databases/{db_id}")

    def create_db(self, parent_page_id: str, title: str, properties: dict) -> dict:
        db = self.req(
            "POST",
            "/databases",
            {
                "parent": {"type": "page_id", "page_id": parent_page_id},
                "title": [{"type": "text", "text": {"content": title}}],
                "is_inline": True,
                "properties": properties,
            },
        )
        self.writable_dbs.add(norm_id(db["id"]))
        return db

    def update_db(self, db_id: str, payload: dict) -> dict:
        self._check_writable(db_id)
        return self.req("PATCH", f"/databases/{db_id}", payload)

    # ---------- 데이터베이스 행(페이지) ----------
    def allow_write(self, db_id: str) -> None:
        self.writable_dbs.add(norm_id(db_id))

    def _check_writable(self, db_id: str) -> None:
        if norm_id(db_id) not in self.writable_dbs:
            raise ReadOnlyViolation(f"쓰기 금지 데이터베이스: {db_id}")

    def create_row(self, db_id: str, properties: dict) -> dict:
        self._check_writable(db_id)
        return self.req(
            "POST", "/pages", {"parent": {"database_id": db_id}, "properties": properties}
        )

    def update_row(self, row: dict, properties: dict | None = None, archived: bool | None = None) -> dict:
        parent = row.get("parent", {})
        self._check_writable(parent.get("database_id", ""))
        body: dict = {}
        if properties is not None:
            body["properties"] = properties
        if archived is not None:
            body["archived"] = archived
        return self.req("PATCH", f"/pages/{row['id']}", body)


def _last_top_level(results: list[dict], sent: list[dict]) -> str:
    # append 응답의 results는 최상위 블록 기준이다
    return results[-1]["id"]


# ---------- rich text 도우미 ----------

def rt(text: str, color: str | None = None, bold: bool = False) -> list[dict]:
    text = text or ""
    if not text:
        return []
    out = []
    for i in range(0, len(text), MAX_TEXT):
        item = {"type": "text", "text": {"content": text[i : i + MAX_TEXT]}}
        ann = {}
        if color:
            ann["color"] = color
        if bold:
            ann["bold"] = True
        if ann:
            item["annotations"] = ann
        out.append(item)
    return out


def plain(rich: list[dict] | None) -> str:
    return "".join(x.get("plain_text", x.get("text", {}).get("content", "")) for x in (rich or []))


def rich_sig(rich: list[dict] | None) -> tuple:
    """비교용 서명: (글자, 색) 목록."""
    color = ""
    for x in rich or []:
        c = x.get("annotations", {}).get("color", "default")
        if c and c != "default":
            color = c
    return (plain(rich), color)


def block_text(block: dict) -> str:
    t = block.get("type")
    return plain(block.get(t, {}).get("rich_text"))
