# Changes: appendix and report flag captures taken on an earlier route (length or endpoint).
"""Ordered, case-local captures for the live report. Frozen reports stay immutable."""
from __future__ import annotations

import base64
import json
import math
from contextlib import closing
from io import BytesIO
import sqlite3
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

from app.caseref import CaseRef
from app.versions import _esc, _fmt_ras


class Capture(BaseModel):
    model_config = ConfigDict(extra="forbid")
    view: Literal["inside", "outside", "split"]
    simulated: bool
    station: float = Field(ge=0, allow_inf_nan=False)
    length: float = Field(gt=0, allow_inf_nan=False)
    endpoint: tuple[FiniteFloat, FiniteFloat, FiniteFloat]
    image: str = Field(max_length=8_000_000)


def _images(data: str) -> tuple[bytes, bytes]:
    from PIL import Image

    if len(data) > 8_000_000 or not data.startswith("data:image/jpeg;base64,"):
        raise ValueError("Invalid snapshot")
    try:
        raw = base64.b64decode(data.split(",", 1)[1], validate=True)
        with Image.open(BytesIO(raw), formats=["JPEG"]) as source:
            if max(source.size) > 2000 or min(source.size) < 16:
                raise ValueError("Invalid snapshot size")
            image = source.convert("RGB")
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError("Invalid snapshot image") from exc
    full, thumb = BytesIO(), BytesIO()
    image.save(full, "JPEG", quality=95, subsampling=0)
    image.thumbnail((192, 112))
    image.save(thumb, "JPEG", quality=82)
    return full.getvalue(), thumb.getvalue()


def _file(ref: CaseRef):
    return ref.case_json.parent / "report-snapshots.sqlite3"


def append(ref: CaseRef, capture: Capture) -> int:
    if capture.station > capture.length:
        raise ValueError("Invalid route position")
    full, thumb = _images(capture.image)
    with closing(sqlite3.connect(_file(ref))) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT, metadata TEXT NOT NULL,
            full BLOB NOT NULL, thumb BLOB NOT NULL)""")
        cursor = db.execute("INSERT INTO snapshots(metadata,full,thumb) VALUES(?,?,?)",
                            (capture.model_dump_json(exclude={"image"}), full, thumb))
        return cursor.lastrowid


def remove(ref: CaseRef, number: int) -> bool:
    if not _file(ref).is_file() or not 0 < number < 2**63:
        return False
    with closing(sqlite3.connect(_file(ref))) as db, db:
        return db.execute("DELETE FROM snapshots WHERE id=?", (number,)).rowcount == 1


def full_image(ref: CaseRef, number: int) -> bytes | None:
    path = _file(ref)
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT full FROM snapshots WHERE id=?", (number,)).fetchone()
    return row[0] if row else None


def snapshots(ref: CaseRef, *, full=False) -> list[dict]:
    path = _file(ref)
    if not path.is_file():
        return []
    column = "full" if full else "thumb"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return [
            {**json.loads(meta), "id": number,
             "image": "data:image/jpeg;base64," + base64.b64encode(image).decode("ascii")}
            for number, meta, image in db.execute(
                f"SELECT id,metadata,{column} FROM snapshots ORDER BY id")
        ]


def overview(ref: CaseRef, maps: dict[str, str]) -> str:
    figures = []
    for key, title in (("anatomical", "Anatomical 3D"), ("topology", "Topology map")):
        full, _ = _images(maps.get(key, ""))
        data = base64.b64encode(full).decode("ascii")
        figures.append(
            f'<figure><figcaption><b>{title}</b></figcaption>'
            f'<img src="data:image/jpeg;base64,{data}" alt="{title}"></figure>'
        )
    return (
        '<section class="snapshots overview"><h2>Airway maps</h2>'
        f'<p class="meta">Case {_esc(ref.case_id)} · current plan</p>'
        + "".join(figures)
        + '<p class="foot">The topology map shows branching order. Distances and angles '
          'are schematic. CT simulation · research use only.</p></section>'
    )


def _earlier_route(item: dict, route: dict | None) -> bool:
    """True when a capture was not taken on the report's current route."""
    if route is None:
        return False
    if not route.get("present") or route.get("stale") or route.get("length") is None:
        return True
    if abs(item["length"] - float(route["length"])) > 0.5:
        return True
    try:
        gap = math.dist(item["endpoint"], route["endpoint"])
    except (KeyError, TypeError, ValueError):
        return False  # unknown endpoint: the length rule above is all we have
    return gap > 0.5


def earlier_route_warning(ref: CaseRef, route: dict) -> str:
    """One warning line naming captures (1-based) from an earlier route; empty if none."""
    numbers = [n for n, item in enumerate(snapshots(ref), 1) if _earlier_route(item, route)]
    if not numbers:
        return ""
    label = "Snapshot" if len(numbers) == 1 else "Snapshots"
    return (
        f'<p class="warn"><b>{label} {", ".join(map(str, numbers))}</b> '
        'came from an earlier route and '
        f'{"is" if len(numbers) == 1 else "are"} not part of the current plan.</p>'
    )


def appendix(ref: CaseRef, route: dict | None = None) -> str:
    items = snapshots(ref, full=True)
    pages = []
    for start in range(0, len(items), 2):
        figures = []
        for index, item in enumerate(items[start:start + 2], start + 1):
            view = {"inside": "Inside", "outside": "Outside", "split": "Inside and outside"}[item["view"]]
            appearance = " · simulated mucosa" if item["simulated"] else ""
            if _earlier_route(item, route):
                appearance += " · captured on an earlier route"
            figures.append(
                f'<figure><img src="{item["image"]}" alt="Snapshot {index}">'
                f'<figcaption><b>{index:02d} &nbsp; {view}</b>{appearance} · '
                f'{item["station"]:.1f} of {item["length"]:.1f} mm along the route<br>'
                f'Airway endpoint at capture (RAS, mm) {_esc(_fmt_ras(item["endpoint"]))}'
                '</figcaption></figure>'
            )
        pages.append(
            '<section class="snapshots"><h2>Endoluminal snapshots</h2>'
            f'<p class="meta">Case {_esc(ref.case_id)} · capture order · '
            f'{start // 2 + 1} of {(len(items) + 1) // 2} sheets</p>'
            + "".join(figures)
            + '<p class="foot">CT simulation · research use only. Captures retain their original '
              'route positions even if the plan changes.</p></section>'
        )
    return "".join(pages)
