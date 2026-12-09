"""Rebuild the on-device module list from the desktop host catalog.

The iPhone app reads this JSON from the app bundle. It never downloads modules.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.core.platforms import ACTIVE, PLATFORM_CATALOG

DRAMA = {
    "dramabox",
    "netshort",
    "flickreels",
    "stardusttv",
    "starshort",
    "goodshort",
    "dramawave",
    "freereels",
    "reelshort",
    "hongguo",
    "idrama",
    "bilitv",
    "wetv",
    "iqiyi",
    "dramabite",
    "vigloo",
    "kisskh",
    "flextv",
    "melolo",
    "kolabkhmer",
}
FILES = {"scraped"}
OUT = Path(__file__).resolve().parents[1] / "CamDotKit/Sources/CamDotKit/Resources/modules.json"


def features_for(engine: str, group: str) -> list[str]:
    if engine == "direct":
        return [
            "Direct video, audio, image, and HLS links",
            "Saves the file into the Files app on this iPhone",
        ]
    if engine == "unavailable":
        return ["Listed here. This iPhone build does not download it yet."]
    if group == "Drama":
        return [
            "Public episode and series pages for this host",
            "Saves a video, audio, or image linked from the page",
            "Saves an HLS playlist (.m3u8) on this iPhone",
        ]
    return [
        "Public posts and pages for this host",
        "Saves a video, audio, or image linked from the page",
        "Saves an HLS playlist (.m3u8) on this iPhone",
    ]


def main() -> None:
    modules = []
    for entry in PLATFORM_CATALOG:
        eid = entry["id"]
        status = entry["status"]
        if eid in FILES:
            group, engine = "Files", "direct"
        elif status != ACTIVE:
            group, engine = "Other", "unavailable"
        elif eid in DRAMA:
            group, engine = "Drama", "page"
        else:
            group, engine = "Social", "page"
        limits = list(entry["limits"])
        if engine != "unavailable":
            limits.append(
                "On iPhone, CamDot reads public files and HLS from the link. "
                "Login-only players stay on the desktop app."
            )
        modules.append(
            {
                "id": eid,
                "name": entry["name"],
                "hosts": list(entry["hosts"]),
                "status": status,
                "features": features_for(engine, group),
                "limits": limits,
                "group": group,
                "engine": engine,
                "local": True,
                "price": "free",
                "source": "bundle",
            }
        )
    payload = {"source": "bundle", "price": "free", "modules": modules}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2) + "\n")
    print(f"wrote {len(modules)} modules to {OUT}")


if __name__ == "__main__":
    main()
