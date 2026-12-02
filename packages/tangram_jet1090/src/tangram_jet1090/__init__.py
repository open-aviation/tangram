from __future__ import annotations

import logging
import shutil
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated, Literal

import httpx
import platformdirs
import tangram_core
from annotated_types import Ge, Le
from fastapi import APIRouter, HTTPException
from fastapi.responses import ORJSONResponse, Response
from pydantic import TypeAdapter
from tangram_core.config import FrontendMutable

try:
    import polars as pl

    _HISTORY_AVAILABLE = True
except ImportError:
    _HISTORY_AVAILABLE = False


log = logging.getLogger(__name__)

router = APIRouter(
    prefix="/jet1090",
    tags=["jet1090"],
    responses={404: {"description": "Not found"}},
)


@router.get("/data/{icao24}")
async def get_trajectory_data(
    icao24: str, backend_state: tangram_core.InjectBackendState
) -> Response:
    """Get the full trajectory for a given ICAO24 address."""
    if not _HISTORY_AVAILABLE:
        raise HTTPException(
            status_code=501,
            detail="History feature is not installed.",
        )

    redis_key = "tangram:history:table_uri:jet1090"
    table_uri_bytes = await backend_state.redis_client.get(redis_key)

    if not table_uri_bytes:
        raise HTTPException(status_code=404, detail="Table 'jet1090' not found.")
    table_uri = table_uri_bytes.decode("utf-8")

    try:
        df = (
            pl.scan_delta(table_uri)
            .filter(pl.col("icao24") == icao24)
            .with_columns(pl.col("timestamp").dt.epoch(time_unit="us") / 1000000)
            .sort("timestamp")
            .collect()
        )
        return Response(df.write_json(), media_type="application/json")
    except Exception as e:  # ruff: ignore[BLE001] api boundary normalizes backend failures
        log.error(f"Failed to query trajectory for {icao24}: {e}")
        raise HTTPException(status_code=500, detail="Failed to query trajectory data.")


@router.get("/search")
async def search_flights(
    q: str, backend_state: tangram_core.InjectBackendState
) -> Response:
    if not _HISTORY_AVAILABLE:
        return ORJSONResponse(content=[])

    redis_key = "tangram:history:table_uri:jet1090"
    table_uri_bytes = await backend_state.redis_client.get(redis_key)
    if not table_uri_bytes:
        return ORJSONResponse(content=[])
    table_uri = table_uri_bytes.decode("utf-8")

    try:
        df = pl.scan_delta(table_uri)
        q_lower = q.lower()

        candidates = (
            df.filter(
                pl.col("callsign").str.to_lowercase().str.contains(q_lower)
                | pl.col("icao24").str.contains(q_lower)
            )
            .select("icao24")
            .unique()
            .head(20)
            .collect()
        )
        candidate_icaos = candidates["icao24"].to_list()

        if not candidate_icaos:
            return ORJSONResponse(content=[])

        intervals = (
            df.filter(pl.col("icao24").is_in(candidate_icaos))
            .sort(["icao24", "timestamp"])
            .with_columns(pl.col("callsign").forward_fill().over("icao24"))
            .with_columns(
                gap_minutes=(
                    pl.col("timestamp") - pl.col("timestamp").shift(1)
                ).dt.total_minutes()
            )
            .with_columns(
                new_interval=(
                    (pl.col("gap_minutes") >= 30)
                    | (pl.col("icao24") != pl.col("icao24").shift(1))
                    | (pl.col("callsign") != pl.col("callsign").shift(1))
                ).fill_null(True)
            )
            .with_columns(interval_id=pl.col("new_interval").cast(pl.Int64).cum_sum())
            .group_by(["icao24", "callsign", "interval_id"])
            .agg(
                start_ts=pl.col("timestamp").min(),
                end_ts=pl.col("timestamp").max(),
                n_rows=pl.len(),
                lat=pl.col("latitude").mean(),
                lon=pl.col("longitude").mean(),
            )
            .filter(
                (pl.col("n_rows") >= 5)
                & (
                    pl.col("callsign").str.to_lowercase().str.contains(q_lower)
                    | pl.col("icao24").str.contains(q_lower)
                )
            )
            .with_columns(
                duration=((pl.col("end_ts") - pl.col("start_ts")).dt.total_seconds()),
            )
            .sort(["start_ts"], descending=True)
            .collect()
        )
        return Response(intervals.write_json(), media_type="application/json")
    except Exception as e:  # ruff: ignore[BLE001] api boundary normalizes backend failures
        log.error(f"Search failed: {e}")
        return ORJSONResponse(content=[])


@router.get("/history/{icao24}/{start_timestamp}/{end_timestamp}")
async def get_history_slice(
    icao24: str,
    start_timestamp: int,
    end_timestamp: int,
    backend_state: tangram_core.InjectBackendState,
) -> Response:
    if not _HISTORY_AVAILABLE:
        return ORJSONResponse(content=[])

    redis_key = "tangram:history:table_uri:jet1090"
    table_uri_bytes = await backend_state.redis_client.get(redis_key)
    if not table_uri_bytes:
        return ORJSONResponse(content=[])
    table_uri = table_uri_bytes.decode("utf-8")

    start_dt = pl.lit(start_timestamp).cast(pl.Datetime("ms"))
    end_dt = pl.lit(end_timestamp).cast(pl.Datetime("ms"))

    try:
        df = (
            pl.scan_delta(table_uri)
            .filter(
                (pl.col("icao24") == icao24)
                & (pl.col("timestamp") >= start_dt)
                & (pl.col("timestamp") <= end_dt)
            )
            .sort("timestamp")
            .collect()
        )
        return Response(df.write_json(), media_type="application/json")
    except Exception as e:  # ruff: ignore[BLE001] api boundary normalizes backend failures
        log.error(f"History slice failed: {e}")
        return ORJSONResponse(content=[])


@router.get("/route/{callsign}")
async def get_route_data(
    callsign: str, backend_state: tangram_core.InjectBackendState
) -> ORJSONResponse:
    url = "https://flightroutes.opensky-network.org/api/routeset"
    payload = {"planes": [{"callsign": callsign}]}
    client = backend_state.http_client
    try:
        response = await client.post(url, json=payload, timeout=5.0)
        response.raise_for_status()
        data = response.json()
        return ORJSONResponse(content=data)
    except Exception as e:  # ruff: ignore[BLE001] api boundary normalizes backend failures
        log.error(f"Failed to fetch route data for {callsign}: {e}")
        return ORJSONResponse(content=[], status_code=500)


@router.get("/sensors")
async def get_sensors_data(
    backend_state: tangram_core.InjectBackendState,
) -> ORJSONResponse:
    plugin_config = backend_state.config.plugins.get("tangram_jet1090", {})
    config = TypeAdapter(PlanesConfig).validate_python(plugin_config)
    url = f"{config.jet1090_url}/sensors".replace("localhost", "127.0.0.1")

    try:
        response = await backend_state.http_client.get(url, timeout=10.0)
        response.raise_for_status()
        return ORJSONResponse(content=response.json())
    except Exception as e:  # ruff: ignore[BLE001] api boundary normalizes backend failures
        log.error(f"Failed to fetch sensors data from {url}: {e}")
        raise HTTPException(status_code=502, detail=str(e))


@dataclass(frozen=True)
class TrailColorOptions:
    by_attribute: Annotated[
        Literal["altitude", "groundspeed", "vertical_rate", "track"],
        FrontendMutable(),
    ] = "altitude"
    min: Annotated[float, FrontendMutable()] = 0.0
    max: Annotated[float, FrontendMutable()] = 45000.0


@dataclass(frozen=True)
class PlanesConfig:
    jet1090_channel: str = "jet1090"
    history_table_name: str = "jet1090"
    history_control_channel: str = "history:control"
    search_channel: str = "jet1090:search"
    state_vector_expire: int = 20
    stream_interval_secs: float = 1.0
    aircraft_db_url: str = (
        "https://jetvision.de/resources/sqb_databases/basestation.zip"
    )
    jet1090_url: str = "http://localhost:8080"
    path_cache: Path = Path(platformdirs.user_cache_dir("jet1090"))
    log_level: str = "INFO"
    show_route_lines: bool = True
    history_buffer_size: int = 100_000
    history_flush_interval_secs: int = 5
    history_optimize_interval_secs: int = 120
    history_optimize_target_file_size: int = 134217728
    history_vacuum_interval_secs: int = 120
    history_vacuum_retention_period_secs: int | None = 120
    history_checkpoint_interval: int = 10
    topbar_order: int = 50
    sidebar_order: int = 50
    trail_type: Literal["line", "curtain"] = "line"
    trail_color: str | TrailColorOptions = "#600000"
    trail_alpha: float = 0.6
    enable_3d: bool = False
    position_expire: Annotated[int, Ge(1), Le(65535)] = 20
    """How long to show an aircraft at its last known location (seconds).

    Note that not all updates from an aircraft contains a position packet.
    Some only report its speed altitude or identity. If no new location arrives
    within the specified amount of seconds, the icon will disappear from the
    live map.
    """


@dataclass(frozen=True)
class PlanesFrontendConfig(
    tangram_core.config.HasTopbarUiConfig, tangram_core.config.HasSidebarUiConfig
):
    search_channel: str
    show_route_lines: Annotated[bool, FrontendMutable()]
    topbar_order: Annotated[int, FrontendMutable()]
    sidebar_order: Annotated[int, FrontendMutable()]
    trail_type: Annotated[Literal["line", "curtain"], FrontendMutable()]
    trail_color: Annotated[str, FrontendMutable(kind="color")] | TrailColorOptions
    trail_alpha: Annotated[float, Ge(0), Le(1), FrontendMutable()]
    enable_3d: Annotated[bool, FrontendMutable()]


def into_frontend(config: PlanesConfig) -> PlanesFrontendConfig:
    return PlanesFrontendConfig(
        search_channel=config.search_channel,
        show_route_lines=config.show_route_lines,
        topbar_order=config.topbar_order,
        sidebar_order=config.sidebar_order,
        trail_type=config.trail_type,
        trail_color=config.trail_color,
        trail_alpha=config.trail_alpha,
        enable_3d=config.enable_3d,
    )


plugin = tangram_core.Plugin(
    frontend_path="dist-frontend",
    routers=[router],
    config_class=PlanesConfig,
    frontend_config_class=PlanesFrontendConfig,
    into_frontend_config_function=into_frontend,
)


async def ensure_aircraft_db(
    client: httpx.AsyncClient, url: str, path_cache: Path
) -> Path:
    """Return a local BaseStation database, downloading it when necessary.

    jet1090 already [downloads the database](https://github.com/xoolive/jet1090/blob/3c6c90f/crates/rs1090/src/data/aircraft.rs)
    so we reuse it.
    """
    # it's possible for tangram to read a zip/sqlite file that is partially written by
    # jet1090, but we ignore that edge case
    # TODO: maybe use to_thread to avoid blocking
    path_cache.mkdir(parents=True, exist_ok=True)
    zip_path = path_cache / "basestation.zip"
    db_path = path_cache / "basestation.sqb"

    if db_path.exists() and (
        not zip_path.exists()
        or db_path.stat().st_mtime_ns >= zip_path.stat().st_mtime_ns
    ):
        return db_path

    if not zip_path.exists():
        log.info(f"downloading aircraft database from {url} to {zip_path}")
        partial_zip_path = zip_path.with_suffix(".zip.part")
        partial_zip_path.unlink(missing_ok=True)
        try:
            async with client.stream("GET", url, follow_redirects=True) as response:
                response.raise_for_status()
                with partial_zip_path.open("wb") as destination:
                    async for chunk in response.aiter_bytes():
                        destination.write(chunk)
            partial_zip_path.replace(zip_path)
        finally:
            partial_zip_path.unlink(missing_ok=True)

    log.info(f"extracting {zip_path} to {db_path}")
    partial_db_path = db_path.with_suffix(".sqb.part")
    partial_db_path.unlink(missing_ok=True)
    try:
        with zipfile.ZipFile(zip_path, "r") as archive:
            entries = [entry for entry in archive.infolist() if not entry.is_dir()]
            with (
                archive.open(entries[0]) as source,
                partial_db_path.open("wb") as destination,
            ):
                shutil.copyfileobj(source, destination)
        partial_db_path.replace(db_path)
    finally:
        partial_db_path.unlink(missing_ok=True)

    return db_path


@plugin.register_service()
async def run_planes(backend_state: tangram_core.BackendState) -> None:
    from . import _planes

    plugin_config = backend_state.config.plugins.get("tangram_jet1090", {})
    config_planes = TypeAdapter(PlanesConfig).validate_python(plugin_config)
    if not config_planes.enable_3d and config_planes.trail_type == "curtain":
        log.warning(
            "expected 'enable_3d' to be true when using 'curtain' trail type"
            ", switching to 'line'"
        )
        config_planes = replace(config_planes, trail_type="line")

    default_log_level = plugin_config.get(
        "log_level", backend_state.config.core.log_level
    )

    _planes.init_tracing_stderr(default_log_level)

    aircraft_db_path = await ensure_aircraft_db(
        backend_state.http_client,
        config_planes.aircraft_db_url,
        config_planes.path_cache,
    )

    rust_config = _planes.PlanesConfig(
        redis_url=backend_state.config.core.redis_url,
        jet1090_channel=config_planes.jet1090_channel,
        history_table_name=config_planes.history_table_name,
        state_vector_expire=config_planes.state_vector_expire,
        position_expire=config_planes.position_expire,
        stream_interval_secs=config_planes.stream_interval_secs,
        aircraft_db_path=str(aircraft_db_path),
        history_buffer_size=config_planes.history_buffer_size,
        history_flush_interval_secs=config_planes.history_flush_interval_secs,
        history_control_channel=(
            config_planes.history_control_channel
            if "tangram_history" in backend_state.loaded_plugins
            else None
        ),
        history_optimize_interval_secs=config_planes.history_optimize_interval_secs,
        history_optimize_target_file_size=config_planes.history_optimize_target_file_size,
        history_vacuum_interval_secs=config_planes.history_vacuum_interval_secs,
        history_vacuum_retention_period_secs=config_planes.history_vacuum_retention_period_secs,
        history_checkpoint_interval=config_planes.history_checkpoint_interval,
        search_channel=config_planes.search_channel,
    )
    await _planes.run_planes(rust_config)
