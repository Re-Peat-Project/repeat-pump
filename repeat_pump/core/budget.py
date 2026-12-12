"""Budget estimate per sub-KHG (part of stage 11, after the interventions): quantities from the run, priced from ``budget.*``.

Quantities, per sub-KHG and intervention class:

    sekat           the kept sekat of stage 7 (selected sub-KHGs), split by type: standard (wooden), tertiary (narrow wooden),
                    primary (concrete, when ``budget.primary_block`` is "concrete") and leaky/reinforced (concrete).
                    Elsewhere, for a class with sekat, the KLH IPG estimate of the sub-KHG prioritisation (``sekat_tambahan``), labelled so;
                    with concrete primary blocks it is split between primary and secondary canals by their length in the unit
    canal closure   km of canal to close or backfill in the close_canals class: canal density per km2 of peat (primary and secondary,
                    tertiary when the run analyses them) x peat area; with ``canal_closure_segment_idr`` and ``canal_closure_spacing_m``
                    also the number of partial infills (one fill segment every spacing metres), which is then the priced item

Block type by canal class (team review "Canal Blocking for Peatland Restoration", 13 Nov 2026; adopted 19 Nov 2026): concrete or
masonry with a spillway on primary canals, wooden box dams on secondary ones, narrow wooden blocks on tertiary ones.
``budget.primary_block: wooden`` returns to the earlier pricing (every primary and secondary block at the wooden price).
    revegetation    ha ever burnt (burned_ever_frac x area) in the revegetate_fire class
    deep wells      the same burnt area, in revegetate_fire and block_wells, divided by the area one well covers (pi r2)
    pumps           the pump units of stage 10 and their fuel over the design period (when pumping is on)

The sekat, canal closure and well prices follow the cost standard Perdirjen PPKL P.16/2022; revegetation, pumps and fuel are outside it
(``STANDARD_ITEMS``) and are totalled apart (``by_basis``). Every price is a range ``[low, central, high]`` in rupiah of its own year (not adjusted for inflation). A price left null is not
guessed: its quantity is reported and its cost stays empty ("not priced"). The sources of the proposed prices are listed in the
register ``repeat_pump/data/budget_sources.csv`` (one row per figure, with its verification status); every run copies it next to
``budget.csv`` and marks which prices it took from the preset. Cost per m3 of water held uses the same water-held figure as the
interventions.
"""
from __future__ import annotations

import math
from importlib import resources

import numpy as np
import pandas as pd

ITEMS = {  # item -> (unit, budget price key)
    "sekat_standard": ("unit", "sekat_standard_idr"),
    "sekat_reinforced": ("unit", "sekat_reinforced_idr"),
    "sekat_tertiary": ("unit", "sekat_tertiary_idr"),
    "sekat_primary": ("unit", "sekat_primary_idr"),
    "sekat_ipg_estimate": ("unit", "sekat_standard_idr"),
    "sekat_ipg_estimate_primary": ("unit", "sekat_primary_idr"),
    "canal_closure_km": ("km", "canal_closure_idr_per_km"),
    "canal_infill_segments": ("unit", "canal_closure_segment_idr"),
    "revegetation_ha": ("ha", "revegetation_idr_per_ha"),
    "deep_wells": ("unit", "well_idr"),
    "pump_units": ("unit", "pump_idr"),
    "pump_fuel_l": ("L", "fuel_idr_per_l"),
}
SEKAT_CLASSES = {"block", "block_water", "block_wells"}
# Where each price comes from: the national cost standard (Perdirjen PPKL P.16/2022 covers sekat, penimbunan and sumur bor) or outside it
# (revegetation, pumps, fuel: news and listings). The totals are reported for the two groups separately and together.
STANDARD_ITEMS = {"sekat_standard", "sekat_tertiary", "sekat_primary", "sekat_reinforced", "sekat_ipg_estimate", "sekat_ipg_estimate_primary",
                  "canal_closure_km", "canal_infill_segments", "deep_wells"}
SEKAT_ITEMS = ("sekat_standard", "sekat_tertiary", "sekat_primary", "sekat_reinforced")


def concrete_primary(bc) -> bool:
    """True when blocks on primary canals are priced as concrete (``budget.primary_block`` "concrete" and a primary price set)."""
    return str(getattr(bc, "primary_block", None) or "wooden").lower() == "concrete" and getattr(bc, "sekat_primary_idr", None) is not None


def infill_on(bc) -> bool:
    return getattr(bc, "canal_closure_segment_idr", None) is not None and bool(getattr(bc, "canal_closure_spacing_m", None))


def budget_sources(cfg) -> list[dict]:
    """The source register, one row per figure, with ``run_value`` (the price the run used) and ``applies``: true when the run
    took that price from the proposed-defaults preset, so the row describes it; false when the run config set its own value."""
    import csv
    text = resources.files("repeat_pump.data").joinpath("budget_sources.csv").read_text(encoding="utf8")
    rows = list(csv.DictReader(text.splitlines()))
    keys = set(cfg.preset["keys"]) if cfg.preset else set()
    for r in rows:
        k = r["key"]
        r["run_value"] = getattr(cfg.budget, k, None) if hasattr(cfg.budget, k) else None
        r["applies"] = f"budget.{k}" in keys if hasattr(cfg.budget, k) else None
    return rows


def _price(bc, key: str):
    v = getattr(bc, key, None)
    if v is None:
        return None
    v = list(v) if isinstance(v, (list, tuple)) else [v, v, v]
    return v if len(v) == 3 else [v[0], v[0], v[0]]


def quantities(units: pd.DataFrame, kept: pd.DataFrame | None, pumps: list, cfg) -> pd.DataFrame:
    """One row per (sub-KHG, item) with the quantity and where it comes from."""
    bc = cfg.budget
    rows = []
    tertiary = "tersier" in [str(c).lower() for c in (cfg.topology.canal_classes or ["primer", "sekunder", "tersier"])]
    from .sekat import block_keys
    bk = block_keys(cfg)                       # sekat.block_classes: classes left open get no block, estimate or canal closure
    may = (lambda k: bk is None or k in bk)
    closure_cols = tuple(c for c, k in (("u_canal_primary", "primary"), ("u_canal_secondary", "secondary")) if may(k)) \
        + (("u_canal_tertiary",) if tertiary and may("tertiary") else ())
    cover_ha = math.pi * (bc.well_radius_m or 0) ** 2 / 1e4 if bc.well_radius_m else None
    if kept is not None and len(kept) and "subkhg_id" in kept:
        # wooden blocks on a tertiary canal have their own price (the narrow-canal type); on a primary canal the concrete type when
        # budget.primary_block is "concrete"; every other class takes the standard price
        cls_ = kept["canal_class"].astype(str).str.lower() if "canal_class" in kept else pd.Series("", index=kept.index)
        tert, prim = cls_.str.contains("tersier|tertiary"), cls_.str.contains("primer|primary")
        st = np.where(tert & (kept["sekat_type"] == "standard"), "tertiary", kept["sekat_type"])
        if concrete_primary(bc):
            st = np.where(prim & (kept["sekat_type"] == "standard"), "primary", st)
        kept = kept.assign(sekat_type=st)
    by_unit = kept.groupby(["subkhg_id", "sekat_type"]).size() if kept is not None and len(kept) and "subkhg_id" in kept else pd.Series(dtype=int)
    for _, u in units.iterrows():
        uid, cls = str(u["subkhg_id"]), u.get("intervention")
        area = float(u.get("area_km2") or 0)
        peat = float(u.get("peat_frac")) if pd.notna(u.get("peat_frac")) else 1.0
        if bool(u.get("sekat_analysed")):
            std = int(by_unit.get((uid, "standard"), 0))
            ter = int(by_unit.get((uid, "tertiary"), 0))
            pri = int(by_unit.get((uid, "primary"), 0))
            rein = int(sum(v for (k, t), v in by_unit.items() if k == uid and t not in ("standard", "tertiary", "primary")))
            rows += [(uid, cls, "sekat_standard", std, "stage 7 kept sekat"), (uid, cls, "sekat_tertiary", ter, "stage 7 kept sekat on a tertiary canal"),
                     (uid, cls, "sekat_reinforced", rein, "stage 7 kept sekat")]
            if concrete_primary(bc):
                rows.append((uid, cls, "sekat_primary", pri, "stage 7 kept sekat on a primary canal (concrete)"))
        elif cls in SEKAT_CLASSES and pd.notna(u.get("sekat_tambahan")):
            n = float(u["sekat_tambahan"])
            p_km, s_km = float(u.get("u_canal_primary") or 0), float(u.get("u_canal_secondary") or 0)
            if not may("primary"):
                p_km = 0.0                     # primary canals stay open: the whole estimate falls on the other classes
            if concrete_primary(bc) and p_km + s_km > 0:
                share = p_km / (p_km + s_km)
                rows += [(uid, cls, "sekat_ipg_estimate", round(n * (1 - share), 1), "KLH IPG estimate x secondary share of primary+secondary canal length"),
                         (uid, cls, "sekat_ipg_estimate_primary", round(n * share, 1), "KLH IPG estimate x primary share of primary+secondary canal length (concrete)")]
            else:
                rows.append((uid, cls, "sekat_ipg_estimate", n, "KLH IPG estimate (sub-KHG prioritisation)"))
        if cls == "close_canals":
            dens = sum(float(u.get(c) or 0) for c in closure_cols)
            km = round(dens * area * peat, 2)
            rows.append((uid, cls, "canal_closure_km", km, "canal density per km2 of peat x peat area"))
            if infill_on(bc):
                sp = float(bc.canal_closure_spacing_m)
                rows.append((uid, cls, "canal_infill_segments", float(math.ceil(km * 1000 / sp)) if km > 0 else 0.0,
                             f"partial infill, one fill segment every {sp:g} m of the canal km"))
        # a blank burnt fraction with a fire frequency of 0 is a unit without burn polygons: 0 ha. Otherwise it stays unknown (NaN, not priced)
        frac = pd.to_numeric(u.get("burned_ever_frac"), errors="coerce")
        if pd.isna(frac) and pd.to_numeric(u.get("u_fire_freq"), errors="coerce") == 0:
            frac = 0.0
        burnt_ha = float(frac) * area * 100
        if cls == "revegetate_fire":
            rows.append((uid, cls, "revegetation_ha", round(burnt_ha, 1), "area ever burnt"))
        if cls in ("revegetate_fire", "block_wells") and cover_ha:
            rows.append((uid, cls, "deep_wells", float("nan") if pd.isna(burnt_ha) else (math.ceil(burnt_ha / cover_ha) if burnt_ha > 0 else 0), f"area ever burnt / {cover_ha:.1f} ha per well"))
    if pumps and cfg.pumping.enabled:
        n = sum(int(p.get("units_needed") or 0) for p in pumps)
        rows.append(("all", "pumps", "pump_units", n, "stage 10"))
        if bc.pump_hours_per_day and bc.fuel_l_per_kwh and cfg.pumping.design_period_days:
            kwh = sum(float(p.get("p_kw") or 0) for p in pumps) * bc.pump_hours_per_day * cfg.pumping.design_period_days
            rows.append(("all", "pumps", "pump_fuel_l", round(kwh * bc.fuel_l_per_kwh), "power x hours x design period x L per kWh"))
    return pd.DataFrame(rows, columns=["subkhg_id", "intervention", "item", "quantity", "basis"])


def price(q: pd.DataFrame, cfg) -> pd.DataFrame:
    bc = cfg.budget
    out = q.copy()
    out["unit"] = [ITEMS[i][0] for i in out["item"]]
    pr = {i: _price(bc, key) for i, (_, key) in ITEMS.items()}
    if pr.get("sekat_tertiary") is None:
        pr["sekat_tertiary"] = pr.get("sekat_standard")      # no tertiary price: the standard wooden price
    if infill_on(bc):
        pr["canal_closure_km"] = None                        # closure is priced by its infill segments; the km stay as the quantity
    for col, k in (("cost_low_idr", 0), ("cost_idr", 1), ("cost_high_idr", 2)):
        out[col] = [None if pr[i] is None else float(qty) * pr[i][k] for i, qty in zip(out["item"], out["quantity"])]
    out["priced"] = out["cost_idr"].notna()
    return out


def by_basis(b: pd.DataFrame) -> dict:
    """Low, central and high totals of the priced items under the cost standard and outside it, in rupiah."""
    out = {}
    for name, mask in (("standard", b["item"].isin(STANDARD_ITEMS)), ("outside_standard", ~b["item"].isin(STANDARD_ITEMS))):
        x = b[mask]
        out[name] = {k: (float(x[c].sum(min_count=1)) if x[c].notna().any() else None) for k, c in (("low_idr", "cost_low_idr"), ("idr", "cost_idr"), ("high_idr", "cost_high_idr"))}
    return out


def spend_curve(kept_all: pd.DataFrame, cfg) -> list:
    """Cumulative cost and cumulative share of the water held, sekat in order of benefit (kept and low-benefit together)."""
    bc = cfg.budget
    std, rein, ter = _price(bc, "sekat_standard_idr"), _price(bc, "sekat_reinforced_idr"), _price(bc, "sekat_tertiary_idr")
    pri = _price(bc, "sekat_primary_idr") if concrete_primary(bc) else None
    if std is None or kept_all is None or not len(kept_all) or "benefit_rank" not in kept_all:
        return []
    d = kept_all.sort_values("benefit_rank")
    cls_ = d["canal_class"].astype(str).str.lower() if "canal_class" in d else pd.Series("", index=d.index)
    types = d["sekat_type"] if "sekat_type" in d else pd.Series("standard", index=d.index)

    def unit_price(t, c):
        if t != "standard":
            return (rein or std)[1]
        if pri and ("primer" in c or "primary" in c):
            return pri[1]
        if "tersier" in c or "tertiary" in c:
            return (ter or std)[1]
        return std[1]
    unit = [unit_price(t, c) for t, c in zip(types, cls_)]
    return [{"n": int(r), "cost_idr": float(c), "cum": float(s)} for r, c, s in zip(d["benefit_rank"], np.cumsum(unit), d["cum_share"])]


def run(ctx, units: pd.DataFrame) -> dict | None:
    """Write the ``budget`` table and return the totals (None when the budget is switched off)."""
    cfg = ctx.cfg
    if not cfg.budget.enabled:
        return None
    kept = ctx.read_layer("sekat_proposed") if ctx.has_layer("sekat_proposed") else None
    cmap = None
    if ctx.has_layer("canals_clean"):
        cc = ctx.read_layer("canals_clean")
        cmap = dict(zip(cc["canal_id"], cc["canal_class"])) if "canal_class" in cc and "canal_id" in cc else None
    if kept is not None and len(kept) and "canal_class" not in kept and "canal_id" in kept and cmap:
        kept = kept.assign(canal_class=kept["canal_id"].map(cmap))
    if kept is not None and len(kept) and "subkhg_id" not in kept and ctx.has_layer("subkhg_selected"):
        import geopandas as gpd
        sel = ctx.read_layer("subkhg_selected")
        # blocks in the clip margin outside the selected sub-KHGs belong to the nearest one: they are part of its plan
        kept = gpd.sjoin_nearest(kept, sel[["subkhg_id", "geometry"]], how="left").drop(columns="index_right")
        kept = kept[~kept.index.duplicated()]
    q = quantities(units, kept, ctx.report.get("pumps", []), cfg)
    b = price(q, cfg)
    b.to_csv(ctx.out_dir / "budget.csv", index=False)
    src = budget_sources(cfg)
    pd.DataFrame(src).to_csv(ctx.out_dir / "budget_sources.csv", index=False)
    if any(r["applies"] and r["status"] not in ("standard", "obtained") for r in src):
        ctx.warn("Stage 12: some budget prices come from news and listings outside the cost standard (revegetation, pumps, fuel) and still need checking; see budget_sources.csv")
    ctx.write_layer("budget", b, "12")
    low = ctx.read_layer("sekat_low_benefit") if ctx.has_layer("sekat_low_benefit") else None
    if low is not None and len(low) and "canal_class" not in low and "canal_id" in low and cmap:
        low = low.assign(canal_class=low["canal_id"].map(cmap))
    parts = [x for x in (kept, low) if x is not None and len(x)]
    allb = pd.concat(parts, ignore_index=True) if parts else None    # a KHG may have no block at all (every proposal outside it)
    held = float(np.nansum(units.loc[units.get("sekat_analysed", False) == True, "held_m3"])) if "held_m3" in units else None   # noqa: E712
    sekat_cost = float(b.loc[b["item"].isin(SEKAT_ITEMS), "cost_idr"].sum(min_count=1) or 0)
    unpriced = sorted(set(b.loc[~b["priced"] & (b["quantity"] > 0), "item"]) - ({"canal_closure_km"} if infill_on(cfg.budget) else set()))
    if unpriced:
        ctx.warn("Stage 12: budget items with a quantity but no price (set budget.* to price them): " + ", ".join(unpriced))
    # sub-KHG whose quantity could not be computed (no canal mapped, burnt area unknown): no cost is added for them, so the total is a floor
    blank = b[b["quantity"].isna()].merge(units[["subkhg_id", "area_km2"]].astype({"subkhg_id": str}), on="subkhg_id", how="left")
    not_estimable = {k: {"n_units": int(len(g)), "area_km2": float(g["area_km2"].sum())} for k, g in blank.groupby("item")}
    by_item = b.groupby("item").agg(quantity=("quantity", "sum"), cost_low_idr=("cost_low_idr", lambda s: s.sum(min_count=1)),
                                    cost_idr=("cost_idr", lambda s: s.sum(min_count=1)), cost_high_idr=("cost_high_idr", lambda s: s.sum(min_count=1)))
    by_class = b.groupby("intervention")["cost_idr"].sum(min_count=1)
    tot = lambda c: float(b[c].sum(min_count=1)) if b[c].notna().any() else None   # noqa: E731
    return dict(price_year=cfg.budget.price_year, primary_block="concrete" if concrete_primary(cfg.budget) else "wooden",
                canal_closure="infill segments every %g m" % cfg.budget.canal_closure_spacing_m if infill_on(cfg.budget) else "per km", total_low_idr=tot("cost_low_idr"), total_idr=tot("cost_idr"), total_high_idr=tot("cost_high_idr"),
                by_item={k: {kk: (None if pd.isna(vv) else float(vv)) for kk, vv in r.items()} for k, r in by_item.iterrows()},
                by_class={k: (None if pd.isna(v) else float(v)) for k, v in by_class.items()}, by_basis=by_basis(b), unpriced=unpriced, not_estimable=not_estimable,
                sekat_cost_idr=sekat_cost or None, idr_per_m3_held=(sekat_cost / held) if sekat_cost and held else None,
                spend_curve=spend_curve(allb, cfg))
