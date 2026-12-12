"""sekat.block_classes: canal classes left out stay in the network but get no new sekat (primary canals kept open for transport)."""
import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString, box

from repeat_pump.core import budget, io, profiles, segments, sekat, topology
from tests.conftest import make_ctx
from tests.fixtures.synthetic import CRS, X0, Y0

PRIM = LineString([(X0, Y0 + 500), (X0 + 1800, Y0 + 500)])
SEC = LineString([(X0 + 300, Y0 + 500), (X0 + 1700, Y0 + 900)])   # the land rises with x: both canals get head-rule sekat


def run(world, **extra):
    cfg, tmp = world
    cfg["inputs"]["sekat_existing"] = None
    cfg["sekat"]["block_classes"] = None
    cfg["sekat"].update(extra)
    gpd.GeoDataFrame({"subkhg_id": ["A"]}, geometry=[box(X0 - 100, Y0, X0 + 2000, Y0 + 1000)], crs=CRS).to_file(tmp / "subkhg.gpkg",
                                                                                                                 driver="GPKG")
    ctx = make_ctx(cfg)
    io.run_stage1(ctx)
    ctx.write_layer("inputs_clipped_canals", gpd.GeoDataFrame({"canal_class": ["Kanal Primer", "Kanal Sekunder"], "depth_m": 2.0,
                                                               "width_m": 4.0}, geometry=[PRIM, SEC], crs=CRS), "1")
    topology.run(ctx); segments.run(ctx); profiles.run(ctx); sekat.run(ctx)
    return ctx


def classes_of(ctx):
    p = ctx.read_layer("sekat_proposed")
    c = ctx.read_layer("canals_clean").set_index("canal_id")["canal_class"]
    return p.canal_id.map(c).tolist(), ctx


def test_null_keeps_every_class(world):
    cls, _ = classes_of(run(world))
    assert any(c == "Kanal Primer" for c in cls)


def test_primary_left_out_gets_no_sekat_but_stays_in_the_network(world):
    allc, _ = classes_of(run(world))
    cls, ctx = classes_of(run(world, block_classes=["sekunder"]))
    assert cls and all(c == "Kanal Sekunder" for c in cls)
    assert len(cls) == sum(c == "Kanal Sekunder" for c in allc)          # the secondary canal's own proposals do not change
    cc = ctx.read_layer("canals_clean")
    assert (cc.canal_class == "Kanal Primer").any()                       # still analysed (profile, flow, outlet)
    assert cc.loc[cc.canal_class == "Kanal Primer", "sekat_flag"].str.contains("no_block_class").all()
    assert ctx.report["sekat_block_classes"]["canals_kept_open"] >= 1


def test_budget_drops_primary_from_closure_and_estimate(world):
    cfg, _ = world
    ctx = run(world, block_classes=["sekunder"])
    units = pd.DataFrame([dict(subkhg_id="U1", intervention="close_canals", area_km2=10.0, peat_frac=1.0, sekat_analysed=False,
                               u_canal_primary=1.0, u_canal_secondary=2.0),
                          dict(subkhg_id="U2", intervention="block", area_km2=10.0, peat_frac=1.0, sekat_analysed=False,
                               u_canal_primary=1.0, u_canal_secondary=1.0, sekat_tambahan=10)])
    q = budget.quantities(units, None, [], ctx.cfg).set_index(["subkhg_id", "item"])["quantity"]
    assert q[("U1", "canal_closure_km")] == 20.0                          # secondary only: 2 km/km2 x 10 km2
    assert ("U2", "sekat_ipg_estimate_primary") not in q.index or q[("U2", "sekat_ipg_estimate_primary")] == 0
    ctx0 = run(world)
    q0 = budget.quantities(units, None, [], ctx0.cfg).set_index(["subkhg_id", "item"])["quantity"]
    assert q0[("U1", "canal_closure_km")] == 30.0
