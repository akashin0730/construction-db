"""結果画面「地図」の下敷き（市区町村の形・鉄道・駅）を public/data/geo/ に作る。形は変わらないので、作ったものをコミットしておく。

  pip install pmtiles mapbox-vector-tile shapely
  python scripts/views_geo.py ../japan-population-map

出典: 国土数値情報「行政区域」「鉄道」「駅別乗降客数」（国土交通省）を加工。もとは地図重ね（japan-population-map）の
tiles/muni.pmtiles・data/rail.geojson・data/passengers.geojson。市区町村は2020年の区域。

座標はズーム9のタイル座標から (440, 200) を引いて2000倍した整数。線と面は、はじめの点と、そのあとの差分の並び。
  geo/japan.json   {都道府県コード: [面…]}   となりの県を薄く描くための粗い形
  geo/<県>.json    {pref, m: [{c 市区町村コード, n 名前, x, y 代表点, g 面}], r: 鉄道の線, s: [[駅名, x, y]…] 乗降客の多い順}
"""
import gzip
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import mapbox_vector_tile as mvt
from pmtiles.reader import MmapSource, Reader
from shapely.affinity import affine_transform
from shapely.geometry import LineString, Point, box, shape
from shapely.ops import unary_union

OUT = Path(__file__).resolve().parent.parent / "public" / "data" / "geo"
Z, OX, OY, UNIT = 9, 440, 200, 2000


def project(lon, lat):
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2
    return (lon + 180) / 360 * 2**Z, y * 2**Z


def to_unit(x, y):
    return round((x - OX) * UNIT), round((y - OY) * UNIT)


def delta(coords):
    out, px, py = [], 0, 0
    for x, y in (to_unit(*c) for c in coords):
        if out and (x, y) == (px, py):
            continue
        out += [x - px, y - py]
        px, py = x, y
    return out


def polygons(geom):
    return [g for g in getattr(geom, "geoms", [geom]) if g.geom_type == "Polygon"]


def rings(geom, tolerance, min_area):
    found = (delta(p.exterior.coords[:-1]) for p in polygons(geom.simplify(tolerance)) if p.area >= min_area)
    return [r for r in found if len(r) >= 6]


def municipalities(path):
    """タイルに切れた形を市区町村コードごとにつなぐ。返り値: {コード: 形}, {コード: (県, 名前)}"""
    parts, names = defaultdict(list), {}
    with open(path, "rb") as f:
        reader = Reader(MmapSource(f))
        x0, y1 = map(int, project(122.5, 24))
        x1, y0 = map(int, project(154, 45.8))
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                blob = reader.get(Z, x, y)
                if not blob:
                    continue
                layer = mvt.decode(gzip.decompress(blob), default_options={"y_coord_down": True})["muni"]
                for feature in layer["features"]:
                    geom = shape(feature["geometry"]).buffer(0).intersection(box(0, 0, 4096, 4096))
                    if geom.is_empty:
                        continue
                    p = feature["properties"]
                    parts[p["code"]].append(affine_transform(geom, [1 / 4096, 0, 0, 1 / 4096, x, y]))
                    names[p["code"]] = (p["pref"], p["name"])
    return {c: unary_union([g.buffer(2e-5) for g in gs]) for c, gs in parts.items()}, names


def stations(path):
    """同じ名前で近い駅は1つにして、乗降客のいちばん多い路線の値を使う。"""
    best = {}
    for f in json.loads(path.read_text(encoding="utf-8"))["features"]:
        x, y = project(*f["geometry"]["coordinates"])
        key = (f["properties"]["n"], round(x * 40), round(y * 40))
        best[key] = max(best.get(key, (0, x, y)), (f["properties"]["v"] or 0, x, y))
    return sorted(((v, k[0], x, y) for k, (v, x, y) in best.items()), reverse=True)


def main(source):
    source = Path(source)
    geo, names = municipalities(source / "tiles" / "muni.pmtiles")
    rail = [LineString([project(*p) for p in f["geometry"]["coordinates"]])
            for f in json.loads((source / "data" / "rail.geojson").read_text(encoding="utf-8"))["features"]
            if f["geometry"]["type"] == "LineString"]
    stops = stations(source / "data" / "passengers.geojson")
    prefs = defaultdict(list)
    for code in sorted(geo):
        prefs[code[:2]].append(code)
    OUT.mkdir(parents=True, exist_ok=True)

    def write(name, obj):
        (OUT / name).write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    japan = {}
    for pref, codes in sorted(prefs.items()):
        land = unary_union([geo[c] for c in codes])
        japan[pref] = rings(land, 4e-3, 2e-5)
        bounds = box(*land.bounds)
        cities = []
        for c in codes:
            x, y = to_unit(*max(polygons(geo[c]), key=lambda g: g.area).representative_point().coords[0])
            cities.append({"c": c, "n": names[c][1], "x": x, "y": y, "g": rings(geo[c], 1e-3, 2e-6)})
        write(f"{pref}.json", {
            "pref": names[codes[0]][0], "m": cities,
            "r": [delta(line.simplify(7e-4).coords) for line in rail if line.intersects(land)],
            "s": [[n, *to_unit(x, y)] for _, n, x, y in stops if bounds.contains(Point(x, y))][:80]})
    write("japan.json", japan)
    print(f"{len(prefs)}都道府県・{len(geo)}市区町村")


if __name__ == "__main__":
    main(sys.argv[1])
