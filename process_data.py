# -*- coding: utf-8 -*-
"""
process_data.py —— 全球站点「逐年积雪深度 / 逐年降水量」Shapefile 清洗与前端格式转换
====================================================================================

用途
----
把宽表（每列一年）的站点 Shapefile 转成 Web 地图可直接 d3.json() 加载的 GeoJSON。

输入
----
1) 降雪深度：SNDP_1929-2024_yearly.shp   （28,092 站，1929–2024 共 96 年）
2) 年降水量：PRCP_1929-2025_yearly.shp   （28,609 站，1929–2025 共 97 年）

输出
----
D:\\GISmap\\text02\\data\\
    snow_data.geojson      站点 + 逐年值数组 + 统计量
    precip_data.geojson
    data_meta.json         年份轴、单位、分级断点、数据规模

关键约定（前端必须遵守）
------------------------
· 每个 Feature 的几何是 Point，坐标顺序 [经度, 纬度]（WGS84）
· properties.v 是**定长数组**，第 i 个元素对应 meta.years[i]，缺测为 null
  → 前端取某年值：feature.properties.v[yearIndex]
· 单位：积雪深度 mm（年均积雪深度）；降水量 mm/d（日均降水强度）
  单位是由数据分布与站点气候值反推的（详见 README_数据说明.md）

用法
----
    python process_data.py                    # 默认参数跑一遍
    python process_data.py --min-years 10     # 只保留有效年数 ≥10 的站
    python process_data.py --sample-step 5    # 每 5 年抽 1 年（体积约降到 1/5）
    python process_data.py --layout wide      # 输出 Value_1929 这种宽表字段

依赖：geopandas pandas numpy
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

# ======================================================================================
# 0. 配置常量
# ======================================================================================

# 两份数据的默认路径（可用命令行参数覆盖）
# 注意：原始 Shapefile 未随仓库分发（体积大且受原提供方授权约束），
#       请从课程数据源下载后用 --snow / --prcp 指定实际路径。
DEFAULT_SNOW = (r'D:\GISmap\text02\1929-2024年全球站点的逐年降雪深度数据'
                r'\【立方数据学社】shp格式的数据\SNDP_1929-2024_yearly.shp')
DEFAULT_PRCP = (r'D:\GISmap\text02\1929-2025年8月份全球站点的逐年降水量数据'
                r'\shp格式的数据\PRCP_1929-2025_yearly.shp')
# 输出目录：默认写到本脚本同级目录下的 data/，保证在任何机器上都能直接跑通
DEFAULT_OUT = str(Path(__file__).resolve().parent / 'data')

# 各数据集的缺失值「哨兵」：值本身就是 9 的重复，代表缺测，不是真实观测
#   雪深 999.9 ：全表 94% 的单元格是它
#   降水 99.99 ：全表 79% 的单元格是它；而降水真实值上限约 436，99.99 不可能是真实日均值
SENTINEL = {'snow': 999.9, 'prcp': 99.99}

# 物理合理区间，超出即判为脏值
#   雪深：0–5000 mm（5 m 年均积雪深度已是极端）
#   降水：0–600 mm/d（600 mm/d 的日均值已是地球极值）
VALID_RANGE = {'snow': (0.0, 5000.0), 'prcp': (0.0, 600.0)}

# 数值精度（保留小数位）：既够用又能显著压缩 JSON 体积
DECIMALS = {'snow': 2, 'prcp': 3}

UNIT = {'snow': 'mm', 'prcp': 'mm/d'}
UNIT_LABEL = {'snow': '年均积雪深度 (mm)', 'prcp': '日均降水强度 (mm/d)'}


# ======================================================================================
# 1. 统计工具：Theil-Sen 斜率 + Mann-Kendall 检验
# ======================================================================================

_PAIRS_CACHE: dict[int, tuple[np.ndarray, np.ndarray]] = {}


def _pairs(n: int) -> tuple[np.ndarray, np.ndarray]:
    """缓存上三角索引，避免每个站点都重新生成（2 万站时差别巨大）。"""
    if n not in _PAIRS_CACHE:
        _PAIRS_CACHE[n] = np.triu_indices(n, 1)
    return _PAIRS_CACHE[n]


def theilsen_mk(years: np.ndarray, values: np.ndarray, min_years: int = 10):
    """
    返回 (每 10 年变化量, 显著性 p 值, 参与计算的年数)。

    · Theil-Sen：取所有点对斜率的中位数。相比最小二乘，它对离群值稳健，
      适合本数据这种强右偏（少数高山站雪深极大）的分布。
    · Mann-Kendall：非参数趋势检验，不假设数据正态，同样抗离群。
    """
    mask = np.isfinite(values)
    y = years[mask].astype(float)
    v = values[mask].astype(float)
    n = len(v)
    if n < min_years or n < 3:
        return None, None, n

    # 所有点对的斜率，取中位数 → 换算为「每 10 年」
    i, j = _pairs(n)
    dy = y[j] - y[i]
    ok = dy != 0
    if not ok.any():
        return None, None, n
    slope = float(np.median((v[j] - v[i])[ok] / dy[ok])) * 10.0

    # Mann-Kendall S 统计量 + 正态近似（含结点校正）
    s = float(np.sum(np.sign(v[j] - v[i])))
    _, counts = np.unique(v, return_counts=True)
    tie = float(np.sum(counts * (counts - 1) * (2 * counts + 5)))
    var = (n * (n - 1) * (2 * n + 5) - tie) / 18.0
    if var <= 0:
        return slope, None, n
    z = (s - 1) / math.sqrt(var) if s > 0 else (s + 1) / math.sqrt(var) if s < 0 else 0.0
    p = 2.0 * (1.0 - 0.5 * (1.0 + math.erf(abs(z) / math.sqrt(2.0))))
    return slope, float(p), n


def quantile_breaks(values: np.ndarray, k: int = 6) -> list[float]:
    """
    分位数分级：每级站点数量大致相等。

    为什么不用等间距或 Jenks：站点年均值的分布极度右偏（雪深 10–2989 mm，
    中位数只有 110），等间距会把 90% 的站压进最低一级，Jenks 也会偏向长尾。
    分位数让每一级的站点数相同，图面差异才拉得开。
    """
    v = values[np.isfinite(values)]
    if v.size == 0:
        return []
    qs = np.quantile(v, np.linspace(0, 1, k + 1)[1:-1])
    lo, hi = float(v.min()), float(v.max())
    out: list[float] = []
    for q in qs:
        q = float(q)
        if q <= lo or q >= hi:          # 落在极值上的断点会切出空档（如 0–0），丢弃
            continue
        if not out or q > out[-1]:      # 保证严格递增
            out.append(q)
    return out


def jenks_like_breaks(values: np.ndarray, k: int = 5) -> list[float]:
    """
    一维 k-means 近似自然断点（无需 jenkspy 依赖）。
    用于给前端图例提供 5 级断点，避免前端自己乱算等间距分级。
    """
    v = values[np.isfinite(values)]
    if v.size == 0:
        return []
    if np.unique(v).size <= k:
        return [float(x) for x in np.unique(v)[:-1]]

    qs = np.quantile(v, np.linspace(0, 1, k + 1))
    centers = np.array([np.median(v[(v >= qs[t]) & (v <= qs[t + 1])])
                        if np.any((v >= qs[t]) & (v <= qs[t + 1])) else qs[t]
                        for t in range(k)], dtype=float)
    for _ in range(60):
        d = np.abs(v[:, None] - centers[None, :])
        lab = d.argmin(axis=1)
        new = np.array([v[lab == c].mean() if np.any(lab == c) else centers[c]
                        for c in range(k)])
        if np.allclose(new, centers, rtol=0, atol=1e-9):
            break
        centers = new
    centers.sort()
    return [float(x) for x in (centers[:-1] + centers[1:]) / 2.0]


# ======================================================================================
# 2. 读取与清洗
# ======================================================================================

def read_shapefile(path: str, kind: str, min_years: int) -> tuple[pd.DataFrame, list[int], dict]:
    """
    读取一个宽表点 Shapefile，返回：
        · 站点表（含 lon/lat 与逐年值矩阵）
        · 年份列表
        · 清洗审计信息
    """
    import geopandas as gpd

    if not Path(path).exists():
        raise FileNotFoundError(f'找不到文件：{path}')

    print(f'  读取 {Path(path).name} ...', flush=True)
    t0 = time.time()
    gdf = gpd.read_file(path)
    print(f'    完成：{len(gdf):,} 行 × {len(gdf.columns)} 列，耗时 {time.time() - t0:.1f}s', flush=True)

    # ---- 坐标系统一为 WGS84 ----
    if gdf.crs is None:
        print('    [警告] 文件没有 .prj，按 WGS84 处理', flush=True)
        gdf = gdf.set_crs(4326)
    elif gdf.crs.to_epsg() != 4326:
        # 本数据的 .prj 是 “GCS_unknown + WGS_1984 椭球”，本身就是经纬度，
        # 只是没有登记 EPSG 代号 → 直接标记为 4326，不做无谓的重投影。
        if gdf.crs.is_geographic:
            gdf = gdf.set_crs(4326, allow_override=True)
            print('    [坐标系] 已是经纬度，标记为 EPSG:4326', flush=True)
        else:
            print(f'    [重投影] {gdf.crs.to_string()[:40]}... -> EPSG:4326', flush=True)
            gdf = gdf.to_crs(4326)

    # ---- 挑出年份列：列名就是 4 位年份 ----
    year_cols = [c for c in gdf.columns if str(c).isdigit() and len(str(c)) == 4]
    year_cols.sort()
    years = [int(c) for c in year_cols]
    if not years:
        raise ValueError('没有找到以年份命名的列，请检查 Shapefile 结构')
    print(f'    年份列：{len(years)} 个（{years[0]}–{years[-1]}）', flush=True)

    # ---- 取出逐年矩阵并清理 ----
    # 注意：pandas 3.x 的 to_numpy() 可能是只读视图，必须 copy 后再改写
    mat = gdf[year_cols].to_numpy(dtype='float64', na_value=np.nan).copy()
    total_cells = mat.size
    sent = SENTINEL[kind]
    lo, hi = VALID_RANGE[kind]

    n_sentinel = int(np.isclose(mat, sent).sum())
    mat[np.isclose(mat, sent)] = np.nan          # ① 哨兵值 → 缺测

    n_negative = int((mat < lo).sum())
    mat[(mat < lo) | (mat > hi)] = np.nan        # ② 超物理区间 → 缺测

    n_valid = int(np.isfinite(mat).sum())

    # ---- 取经纬度 ----
    lon = gdf.geometry.x.to_numpy(dtype='float64')
    lat = gdf.geometry.y.to_numpy(dtype='float64')

    # 坐标非法（空值 / 越界）→ 整条剔除。放在合并之前，避免脏坐标影响距离判断
    good_geom = (np.isfinite(lon) & np.isfinite(lat)
                 & (np.abs(lon) <= 180) & (np.abs(lat) <= 90))
    n_bad_geom = int((~good_geom).sum())
    if n_bad_geom:
        print(f'    [剔除] 非法坐标 {n_bad_geom} 条', flush=True)
        mat = mat[good_geom]
        lon, lat = lon[good_geom], lat[good_geom]

    ids = (gdf['STATION'].astype(str).str.strip().to_numpy()[good_geom]
           if 'STATION' in gdf.columns else np.arange(len(lon)).astype(str))

    # 站号是定宽 11 位编码，但部分记录曾被当作数字存储，丢了前导零：
    # 同一个 LERWICK 站会出现 '03005099999' 与 '3005099999' 两种写法。
    # 不统一就会把一座站算成两座。这里补零到 11 位对齐。
    ids = np.array([s.zfill(11) if s.isdigit() and len(s) < 11 else s for s in ids],
                   dtype=object)
    names = (gdf['NAME'].astype(str).str.strip().to_numpy()[good_geom]
             if 'NAME' in gdf.columns else np.array([''] * len(lon)))
    elevs = (pd.to_numeric(gdf['ELEVATION'], errors='coerce').to_numpy(dtype='float64')[good_geom]
             if 'ELEVATION' in gdf.columns else np.full(len(lon), np.nan))

    # ---- 合并重复站号 ----
    # 同一 STATION 编号在数据里可能对应多条记录（站址微调或坐标精度不同），
    # 例如 BOISE 机场被拆成 43 年和 5 年两条。若不合并，地图上会重叠两个点，
    # 点开看到的是残缺的那条序列。这里按编号 + 位置判定是否为同一站。
    ids, names, elevs, lon, lat, mat, merge_info = merge_same_station(
        ids, names, elevs, lon, lat, mat)
    if merge_info['merged'] or merge_info['renamed']:
        print(f"    [去重] 同站合并 {merge_info['merged']} 条，"
              f"异地同名保留并改名 {merge_info['renamed']} 条", flush=True)

    # ---- 统计每个站点的有效年数与均值（在合并之后算，才是真实覆盖）----
    n_valid_arr = np.isfinite(mat).sum(axis=1)
    mean_arr = np.full(len(ids), np.nan)
    has_data = n_valid_arr > 0
    if has_data.any():
        mean_arr[has_data] = np.nanmean(mat[has_data], axis=1)

    df = pd.DataFrame({
        'id': ids, 'name': names, 'elev': elevs,
        'lon': lon, 'lat': lat,
        'n_valid': n_valid_arr, 'mean': mean_arr,
    })

    # ---- 按有效年数过滤 ----
    before = int(gdf.shape[0])
    keep = df['n_valid'].to_numpy() >= min_years
    df = df[keep].reset_index(drop=True)
    mat = mat[keep]
    print(f'    保留有效年数 ≥{min_years} 的站点：{len(df):,} / {before:,}', flush=True)

    audit = {
        'source': str(path),
        'rows_in': before,
        'rows_out': int(len(df)),
        'bad_coordinates': n_bad_geom,
        'duplicate_same_site_merged': merge_info['merged'],
        'duplicate_other_site_renamed': merge_info['renamed'],
        'cells_total': int(total_cells),
        'cells_sentinel': n_sentinel,
        'cells_out_of_range': n_negative,
        'cells_valid': n_valid,
        'valid_ratio': round(n_valid / total_cells, 4),
    }
    return df, mat, years, audit


def merge_same_station(ids, names, elevs, lon, lat, mat, max_offset=0.1):
    """
    处理重复站号。

    · 同一编号、且相距 ≤ max_offset 度（约 11 km）→ 判定为同一站：
      保留观测年数最多的那条，并用其余记录的观测值补它的空缺。
    · 同一编号、但相距更远 → 是两座不同的站共用了编号（数据缺陷）：
      保留两条，给后一条编号加后缀，保证点选不会串站。
    """
    groups: dict[str, list[int]] = {}
    for i, sid in enumerate(ids):
        groups.setdefault(str(sid), []).append(i)

    keep = np.ones(len(ids), dtype=bool)
    new_ids = [str(s) for s in ids]
    merged = 0
    renamed = 0

    for sid, idx in groups.items():
        if len(idx) <= 1:
            continue
        # 基准记录：有效观测最多的那条
        base = max(idx, key=lambda i: int(np.isfinite(mat[i]).sum()))
        for i in idx:
            if i == base:
                continue
            far = (abs(lon[i] - lon[base]) > max_offset
                   or abs(lat[i] - lat[base]) > max_offset)
            if far:
                new_ids[i] = f'{sid}_{i}'      # 不同站，改编号
                renamed += 1
            else:
                # 同一站：用这条记录补齐基准记录的空缺（不覆盖已有观测）
                fill = np.isnan(mat[base]) & np.isfinite(mat[i])
                mat[base][fill] = mat[i][fill]
                keep[i] = False
                merged += 1

    return (np.array(new_ids, dtype=object)[keep], names[keep], elevs[keep],
            lon[keep], lat[keep], mat[keep],
            {'merged': merged, 'renamed': renamed})


# ======================================================================================
# 3. 导出 GeoJSON
# ======================================================================================

def export_geojson(df: pd.DataFrame, mat: np.ndarray, years: list[int],
                   kind: str, out_path: Path, layout: str = 'array',
                   sample_step: int = 1, min_years_trend: int = 10) -> dict:
    """
    把站点表 + 逐年矩阵写成 GeoJSON。

    layout='array' : properties.v = [值, null, 值, ...]，与 meta.years 一一对应（推荐，体积小）
    layout='wide'  : properties.Value_1929 = 值 ...（字段直观，但体积约为 array 的 3 倍）
    """
    dec = DECIMALS[kind]
    years_used = years[::sample_step]
    col_idx = list(range(0, len(years), sample_step))

    ybuf = np.array(years, dtype='float64')
    feats = []
    t0 = time.time()

    for r, row in enumerate(df.itertuples(index=False)):
        vals_full = mat[r]

        trend, p, _ = theilsen_mk(ybuf, vals_full, min_years=min_years_trend)

        props = {
            'id': str(row.id),
            'name': str(row.name)[:40],
            # 高程缺测哨兵：原始 shp 用 -999.9 表示"无高程数据"（高山站常见）。
            # 必须转成 null，否则面板会显示"海拔 -999.9 m"这种假值。
            'elev': (None if (pd.isna(row.elev) or float(row.elev) <= -999)
                     else round(float(row.elev), 1)),
            'n': int(row.n_valid),
            'mean': None if not np.isfinite(row.mean) else round(float(row.mean), dec),
            'trend': None if trend is None else round(float(trend), 4),
            'p': None if p is None else round(float(p), 4),
        }

        if layout == 'array':
            arr = [None if not np.isfinite(vals_full[c]) else round(float(vals_full[c]), dec)
                   for c in col_idx]
            props['v'] = arr
        else:
            for c in col_idx:
                v = vals_full[c]
                props[f'Value_{years[c]}'] = None if not np.isfinite(v) else round(float(v), dec)

        feats.append({
            'type': 'Feature',
            'geometry': {'type': 'Point',
                         'coordinates': [round(float(row.lon), 5), round(float(row.lat), 5)]},
            'properties': props,
        })

        if (r + 1) % 5000 == 0:
            print(f'    已处理 {r + 1:,} / {len(df):,}', flush=True)

    meta = {
        'layer': kind,
        'unit': UNIT[kind],
        'unit_label': UNIT_LABEL[kind],
        'years': years_used,
        'year_index_hint': 'values.v[i] 对应 years[i]，缺测为 null',
        'layout': layout,
        'sample_step': sample_step,
        'n_stations': len(feats),
        'value_min': None,
        'value_max': None,
    }

    valid_vals = mat[:, col_idx]
    finite = valid_vals[np.isfinite(valid_vals)]
    if finite.size:
        meta['value_min'] = round(float(finite.min()), dec)
        meta['value_max'] = round(float(finite.max()), dec)
        # 6 级分位数分级（每级站点数大致相等，图面差异最明显）
        meta['n_classes'] = 6
        meta['class_method'] = 'quantile'
        meta['breaks_mean'] = [round(x, dec) for x in
                               quantile_breaks(df['mean'].to_numpy(), 6)]
        meta['breaks_latest'] = [round(x, dec) for x in
                                 quantile_breaks(valid_vals[:, -1], 6)]

    fc = {'type': 'FeatureCollection', 'meta': meta, 'features': feats}

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(fc, f, ensure_ascii=False, separators=(',', ':'))

    size_mb = out_path.stat().st_size / 1e6
    print(f'    写出 {out_path.name}：{size_mb:.2f} MB，{len(feats):,} 个站点，'
          f'耗时 {time.time() - t0:.1f}s', flush=True)
    return meta


# ======================================================================================
# 4. 主流程
# ======================================================================================

def main() -> int:
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

    ap = argparse.ArgumentParser(
        description='全球站点雪深/降水 Shapefile → Web 地图 GeoJSON')
    ap.add_argument('--snow', default=DEFAULT_SNOW, help='降雪深度 shp 路径')
    ap.add_argument('--prcp', default=DEFAULT_PRCP, help='降水量 shp 路径')
    ap.add_argument('--out', default=DEFAULT_OUT, help='输出目录')
    ap.add_argument('--min-years', type=int, default=5,
                    help='至少要有多年的有效观测才保留该站（默认 5）')
    ap.add_argument('--min-years-trend', type=int, default=10,
                    help='参与趋势计算所需的最少年份（默认 10）')
    ap.add_argument('--sample-step', type=int, default=1,
                    help='年份抽样步长，1=每年（默认），5=每5年')
    ap.add_argument('--layout', choices=['array', 'wide'], default='array',
                    help='array=v数组(默认,体积小) / wide=Value_1929 字段')
    ap.add_argument('--only', choices=['snow', 'prcp', 'both'], default='both')
    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    print('=' * 72)
    print('全球站点气象数据清洗与转换')
    print(f'输出目录：{out_dir}')
    print(f'参数：min_years={args.min_years}  sample_step={args.sample_step}  layout={args.layout}')
    print('=' * 72)

    all_meta = {'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                'crs': 'EPSG:4326', 'layers': {}}
    t_start = time.time()

    jobs = []
    if args.only in ('snow', 'both'):
        jobs.append(('snow', args.snow, out_dir / 'snow_data.geojson'))
    if args.only in ('prcp', 'both'):
        jobs.append(('prcp', args.prcp, out_dir / 'precip_data.geojson'))

    for kind, shp, out_geojson in jobs:
        print(f'\n[{kind.upper()}]')
        try:
            df, mat, years, audit = read_shapefile(shp, kind, args.min_years)
            if len(df) == 0:
                print('  [跳过] 没有站点满足条件，请调小 --min-years', flush=True)
                continue
            meta = export_geojson(df, mat, years, kind, out_geojson,
                                  layout=args.layout,
                                  sample_step=args.sample_step,
                                  min_years_trend=args.min_years_trend)
            meta['audit'] = audit
            all_meta['layers'][kind] = meta
        except Exception as exc:
            print(f'  [失败] {kind}: {exc}', flush=True)
            traceback.print_exc()
            return 1

    meta_path = out_dir / 'data_meta.json'
    with open(meta_path, 'w', encoding='utf-8') as f:
        json.dump(all_meta, f, ensure_ascii=False, indent=2)
    print(f'\n写出 {meta_path.name}')

    print('\n' + '=' * 72)
    print(f'全部完成，总耗时 {time.time() - t_start:.1f}s')
    for kind, m in all_meta['layers'].items():
        print(f'  {kind:5s} 站点 {m["n_stations"]:>6,}  年份 {len(m["years"]):>3}  '
              f'单位 {m["unit"]:<6} 值域 [{m["value_min"]}, {m["value_max"]}]')
    print('=' * 72)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
