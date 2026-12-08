"""Proposals that fall outside the KHG (canal in the run.clip_margin_m margin) are set apart, not counted (sekat.outside_khg)."""
import geopandas as gpd
from shapely.geometry import LineString, box

from repeat_pump.core import io, profiles, segments, sekat, topology
from tests.conftest import make_ctx
from tests.fixtures.synthetic import CRS, X0, Y0

CANAL = LineString([(X0, Y0 + 500), (X0 + 1800, Y0 + 500)])
EDGE = X0 + 900                      # the KHG ends half way along the canal


def run(world, **extra):
    cfg, tmp = world
    cfg["inputs"]["sekat_existing"] = None
    cfg["run"]["clip_margin_m"] = 1000             # as in production (600 m): canal past the KHG edge is read and profiled
    cfg["sekat"].update(extra)
    gpd.GeoDataFrame({"subkhg_id": ["A", "B"]}, geometry=[box(X0, Y0, EDGE, Y0 + 1000), box(X0 + 2500, Y0, X0 + 3000, Y0 + 1000)],
                     crs=CRS).to_file(tmp / "subkhg.gpkg", driver="GPKG")
    ctx = make_ctx(cfg)
    io.run_stage1(ctx)
    ctx.write_layer("inputs_clipped_canals", gpd.GeoDataFrame({"canal_class": ["primer"], "depth_m": 2.0, "width_m": 4.0}, geometry=[CANAL],
                                                              crs=CRS), "1")
    topology.run(ctx); segments.run(ctx); profiles.run(ctx); sekat.run(ctx)
    return ctx


def test_separate_moves_proposals_outside_the_khg_to_their_own_layer(world):
    keep = run(world, outside_khg="keep").read_layer("sekat_proposed")
    ctx = run(world, outside_khg="separate")
    p, out = ctx.read_layer("sekat_proposed"), ctx.read_layer("sekat_outside_khg")
    assert len(out) >= 1 and len(p) + len(out) == len(keep)
    assert (p.geometry.x <= EDGE + 1).all() and (out.geometry.x > EDGE + 1).all()
    assert (out.outside_khg_m > 1).all() and not p.outside_khg.any()
    assert ctx.read_layer("canals_clean").n_outside_khg.iloc[0] == len(out)
    assert any("outside the KHG" in w for w in ctx.warnings)


def test_keep_flags_them_but_counts_them(world):
    ctx = run(world, outside_khg="keep")
    p = ctx.read_layer("sekat_proposed")
    assert p.outside_khg.any() and (p[p.outside_khg].geometry.x > EDGE + 1).all()
    assert len(ctx.read_layer("sekat_outside_khg")) == 0


def test_a_khg_that_holds_the_whole_canal_changes_nothing(world):
    cfg, tmp = world
    ctx = run(world, outside_khg="separate")
    n_cut = len(ctx.read_layer("sekat_proposed"))
    gpd.GeoDataFrame({"subkhg_id": ["A"]}, geometry=[box(X0 - 100, Y0, X0 + 2000, Y0 + 1000)], crs=CRS).to_file(tmp / "subkhg.gpkg",
                                                                                                              driver="GPKG")
    cfg["inputs"]["sekat_existing"] = None
    cfg["run"]["clip_margin_m"] = 1000
    c2 = make_ctx(cfg)
    io.run_stage1(c2)
    c2.write_layer("inputs_clipped_canals", gpd.GeoDataFrame({"canal_class": ["primer"], "depth_m": 2.0, "width_m": 4.0}, geometry=[CANAL],
                                                             crs=CRS), "1")
    topology.run(c2); segments.run(c2); profiles.run(c2); sekat.run(c2)
    assert len(c2.read_layer("sekat_outside_khg")) == 0 and len(c2.read_layer("sekat_proposed")) > n_cut
