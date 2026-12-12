"""Engine contract the QGIS wizard relies on: stale-stage invalidation, failed status, ``check`` JSON."""
import json
from pathlib import Path

import pytest

from repeat_pump import cli
from repeat_pump.core.config import MissingParameters, load_config
from repeat_pump.core.pipeline import ReviewRequired, run_pipeline
from repeat_pump.core.requirements import check, required_by_stage
from tests.fixtures.synthetic import write_cfg

EXAMPLE = Path(__file__).parents[1] / "configs" / "example_khg.yaml"


def _state(ctx):
    return {int(k): v["status"] for k, v in ctx.state["stages"].items()}


def test_rerunning_a_stage_invalidates_later_stages(world):
    cfg, tmp = world
    c = load_config(write_cfg(tmp / "c.yaml", cfg))
    with pytest.raises(ReviewRequired):
        run_pipeline(c)
    with pytest.raises(ReviewRequired):
        run_pipeline(c, accept=[2])                        # stages 3-5 done, 6 awaits review
    ctx = run_pipeline(c, stop_after=3, resume_from=3)    # re-run stage 3 only
    assert _state(ctx) == {1: "done", 2: "done", 3: "done"}, "stages 4-6 must be dropped, not left 'done'"
    with pytest.raises(ReviewRequired):                    # a normal run now recomputes 4, 5 and 6
        run_pipeline(c, accept=[2])


def test_completed_stage_stores_a_fingerprint_that_changes_with_its_settings(world):
    cfg, tmp = world
    c = load_config(write_cfg(tmp / "c.yaml", cfg))
    with pytest.raises(ReviewRequired):
        run_pipeline(c)
    state = json.loads(next(tmp.rglob("run_state.json")).read_text())["stages"]
    now = {s["id"]: s["fingerprint"] for s in check(c)["stages"]}
    assert state["1"]["fingerprint"] == now[1] and state["2"]["fingerprint"] == now[2]
    cfg["topology"]["snap_tolerance_m"] = 3.5                        # a decision changed after the stage ran
    changed = {s["id"]: s["fingerprint"] for s in check(load_config(write_cfg(tmp / "c2.yaml", cfg)))["stages"]}
    assert changed[2] != state["2"]["fingerprint"] and changed[3] == now[3] and changed[1]["run"]["name"] == now[1]["run"]["name"]


def test_a_stage_is_not_invalidated_by_settings_only_later_stages_read(world):
    """Filling in pump settings (stage 10) after routing (stage 9) ran must not mark routing out of date."""
    cfg, tmp = world
    fp = lambda c, i: {s["id"]: s["fingerprint"] for s in check(load_config(write_cfg(tmp / f"{i}.yaml", c)))["stages"]}
    base = fp(cfg, "a")
    cfg["pumping"]["manning_n"] = 0.05                               # a stage 10 setting
    pump = fp(cfg, "b")
    assert pump[9] == base[9] and pump[10] != base[10] and pump[7] == base[7]
    cfg["pumping"]["uphill_penalty_lambda"] = 99                     # read by stage 9 (and stage 10 reads all of pumping)
    lam = fp(cfg, "c")
    assert lam[9] != base[9] and lam[10] != base[10]
    cfg["sekat"]["dA_m"] = 0.5                                       # stage 7 and stage 10 read it
    da = fp(cfg, "d")
    assert da[7] != base[7] and da[10] != lam[10] and da[9] == lam[9]


def test_rerun_drops_warnings_of_the_stage_and_later_ones(world):
    cfg, tmp = world
    c = load_config(write_cfg(tmp / "c.yaml", cfg))
    with pytest.raises(ReviewRequired):
        run_pipeline(c)
    p = next(tmp.rglob("run_state.json"))
    data = json.loads(p.read_text())
    data["warnings"] += ["Stage 2: 9 endpoint(s) snapped (tolerance 2.0 m)", "Stage 5: old", "ACCURACY: kept (stage 1)", "dtm covers only 84%"]
    p.write_text(json.dumps(data))
    with pytest.raises(ReviewRequired):
        run_pipeline(c, resume_from=2, stop_after=2)
    kept = json.loads(p.read_text())["warnings"]
    assert "Stage 2: 9 endpoint(s) snapped (tolerance 2.0 m)" not in kept and "Stage 5: old" not in kept
    assert "ACCURACY: kept (stage 1)" in kept and "dtm covers only 84%" in kept


def test_failed_stage_is_recorded(world):
    cfg, tmp = world
    cfg["hydro"]["breach_max_dist_cells"] = None
    c = load_config(write_cfg(tmp / "c.yaml", cfg))
    with pytest.raises(ReviewRequired):
        run_pipeline(c)
    with pytest.raises(MissingParameters):
        run_pipeline(c, accept=[2])
    state = json.loads(next(tmp.rglob("run_state.json")).read_text())["stages"]
    assert state["3"]["status"] == "failed" and "breach_max_dist_cells" in state["3"]["error"]


def test_check_on_example_config_lists_the_todo_keys():
    out = check(load_config(EXAMPLE))
    by = {s["id"]: s for s in out["stages"]}
    assert len(out["stages"]) == 12 and [s["id"] for s in out["stages"] if s["review"]] == [2, 6, 9]       # stage 12 is optional
    assert {"run.clip_margin_m", "inputs.dtm.vertical_rmse_m", "inputs.moisture.higher_is_wetter"} <= set(by[1]["missing"])
    assert by[1]["recommended_missing"] == ["run.vertical_datum", "inputs.rivers.vertical_datum"]
    assert by[2]["missing"] == ["topology.snap_tolerance_m"]
    assert "prioritise.criteria.burn_freq.weight" in by[6]["missing"] and "prioritise.upstream_buffer_m" in by[6]["missing"]
    assert "pumping.conveyance" in by[10]["missing"] and "pumping.manning_n" not in by[10]["missing"]


def test_check_on_complete_world_is_empty(world):
    cfg, tmp = world
    cfg["pumping"]["allow_gate_addition"] = True
    req = required_by_stage(load_config(write_cfg(tmp / "c.yaml", cfg)))
    assert all(v == [] for v in req.values()), req


def test_check_follows_conveyance_and_demand_mode(world):
    cfg, tmp = world
    cfg["pumping"].update(conveyance="pipe", demand_mode="specific_yield", hazen_williams_c=None, pipe_diameter_m=None)
    req = required_by_stage(load_config(write_cfg(tmp / "c.yaml", cfg)))[10]
    assert "pumping.hazen_williams_c" in req and "pumping.pipe_diameter_m" in req and "pumping.manning_n" not in req


def test_check_cli_prints_json(capsys):
    assert cli.main(["check", "--config", str(EXAMPLE)]) == 0
    assert json.loads(capsys.readouterr().out)["stages"][1]["name"] == "topology"


# ---------------------------------------------------------------- options, datum requirement, progress, reset
def test_check_lists_options_that_are_never_missing_and_skips_auto_accept():
    from repeat_pump.core.requirements import OPTIONS_BY_STAGE, get_value
    out = check(load_config(EXAMPLE))
    opts = {e["key"] for s in out["stages"] for e in s["options"]}
    assert "sekat.dA_m" in opts and "pumping.routing" in opts and "hydro.flow_algorithm" in opts
    assert "review.auto_accept" not in opts, "auto_accept would skip the review stops"
    cfg = load_config(EXAMPLE)
    assert all(get_value(cfg, k) is not None or k.endswith(("overshoot_max_m", "ids", "n", "max_units_per_station", "canal_classes", "river_buffer_m", "source_snap_m", "min_new_spacing_m", "dedup_tol_m", "target_rise_share", "max_blocks", "block_classes", "dtm.source"))
               or k.startswith("budget.") for ks in OPTIONS_BY_STAGE.values() for k in ks)
    assert not (opts & {k for s in out["stages"] for k in s["missing"]} - {"run.vertical_datum"})


def test_both_datums_are_required_once_the_rivers_carry_water_levels(world):
    cfg, tmp = world
    cfg["run"]["vertical_datum"] = None
    cfg["inputs"]["rivers"]["vertical_datum"] = None
    c = load_config(write_cfg(tmp / "c.yaml", cfg))
    s1 = check(c)["stages"][0]
    assert {"run.vertical_datum", "inputs.rivers.vertical_datum"} <= set(s1["missing"])
    assert required_by_stage(c)[1][-2:] == ["run.vertical_datum", "inputs.rivers.vertical_datum"]
    cfg["run"]["vertical_datum"] = cfg["inputs"]["rivers"]["vertical_datum"] = "X"
    assert not {"run.vertical_datum", "inputs.rivers.vertical_datum"} & set(check(load_config(write_cfg(tmp / "d.yaml", cfg)))["stages"][0]["missing"])


def test_progress_lines_only_appear_when_asked_for(world, capsys, monkeypatch):
    cfg, tmp = world
    c = load_config(write_cfg(tmp / "c.yaml", cfg))
    monkeypatch.delenv("REPEAT_PUMP_PROGRESS", raising=False)
    with pytest.raises(ReviewRequired):
        run_pipeline(c, stop_after=2)
    assert "@@progress" not in capsys.readouterr().out
    monkeypatch.setenv("REPEAT_PUMP_PROGRESS", "1")
    run_pipeline(c, stop_after=3, resume_from=3, accept=[2])
    lines = [l for l in capsys.readouterr().out.splitlines() if l.startswith("@@progress|3|")]
    assert lines[0].split("|")[2] == "0.000" and lines[-1].split("|")[2] == "1.000"


def test_reset_removes_only_what_the_engine_wrote(world):
    from repeat_pump.core.pipeline import reset_run
    cfg, tmp = world
    cfgfile = write_cfg(tmp / "c.yaml", cfg)
    c = load_config(cfgfile)
    with pytest.raises(ReviewRequired):
        run_pipeline(c)
    out = Path(c.base_dir) / c.run.output_gpkg
    removed = reset_run(c)
    assert removed and not out.exists() and not (out.parent / "run_state.json").exists()
    assert cfgfile.exists() and (tmp / "dtm.tif").exists(), "config and inputs must survive a reset"
    assert reset_run(c) == []


def test_reset_command_line(world):
    cfg, tmp = world
    cfgfile = write_cfg(tmp / "c.yaml", cfg)
    with pytest.raises(ReviewRequired):
        run_pipeline(load_config(cfgfile))
    assert cli.main(["reset", "--config", str(cfgfile)]) == 0 and not list(tmp.rglob("run_state.json"))


def test_stage1_fingerprint_follows_the_content_of_the_canal_edits_file(tmp_path):
    """The edits file keeps its path while it is edited in QGIS: stage 1 (and so every later stage) must still go out of date."""
    import geopandas as gpd
    from shapely.geometry import LineString

    from repeat_pump.core.config import Config
    from repeat_pump.core.requirements import canal_edits_digest, fingerprint
    from tests.fixtures.synthetic import CRS, X0, Y0, build_world
    _, cfg = build_world(tmp_path)
    assert canal_edits_digest(Config.model_validate(cfg)) is None and fingerprint(Config.model_validate(cfg), 1)["canal_edits_digest"] is None
    path = tmp_path / "edits.gpkg"
    gpd.GeoDataFrame({"action": ["add"]}, geometry=[LineString([(X0, Y0), (X0 + 10, Y0)])], crs=CRS).to_file(path, layer="canal_edits", driver="GPKG")
    cfg["inputs"]["canal_edits"] = {"path": str(path), "layer": "canal_edits"}
    one = fingerprint(Config.model_validate(cfg), 1)
    assert one["canal_edits_digest"] and fingerprint(Config.model_validate(cfg), 1) == one            # stable while the file is untouched
    gpd.GeoDataFrame({"action": ["add", "delete"]}, geometry=[LineString([(X0, Y0), (X0 + 10, Y0)]), LineString([(X0, Y0 + 5), (X0 + 10, Y0 + 5)])],
                     crs=CRS).to_file(path, layer="canal_edits", driver="GPKG")
    assert fingerprint(Config.model_validate(cfg), 1) != one
    assert "canal_edits_digest" not in fingerprint(Config.model_validate(cfg), 2)
