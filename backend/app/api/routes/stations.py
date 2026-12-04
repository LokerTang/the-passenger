"""车站与城市检索接口。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

router = APIRouter(prefix="/api", tags=["stations"])


@router.get("/cities")
async def hot_cities(request: Request, limit: int = Query(default=24, ge=1, le=60)) -> dict:
    repo = request.app.state.station_repo
    cities = repo.all_cities()[:limit]
    return {
        "total": len(repo.all_cities()),
        "items": [
            {
                "name": c.name,
                "province": c.province,
                "station_count": len(c.stations),
                "stations": [s.name for s in c.stations[:8]],
            }
            for c in cities
        ],
    }


@router.get("/cities/search")
async def search_cities(request: Request, q: str = Query(min_length=1), limit: int = Query(default=10, le=30)) -> dict:
    repo = request.app.state.station_repo
    hits = repo.search_cities(q, limit=limit)
    return {
        "items": [
            {
                "name": c.name,
                "province": c.province,
                "lng": c.lng,
                "lat": c.lat,
                "station_count": len(c.stations),
                "stations": [
                    {"name": s.name, "code": s.code, "county": s.county} for s in c.stations
                ],
            }
            for c in hits
        ]
    }


@router.get("/stats")
async def dataset_stats(request: Request) -> dict:
    repo = request.app.state.station_repo
    cache = request.app.state.cache
    return {
        "stations": repo.size,
        "cities": len(repo.all_cities()),
        "od_cache_entries": cache.od_count(),
    }
