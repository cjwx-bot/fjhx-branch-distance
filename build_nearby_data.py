# -*- coding: utf-8 -*-
"""由资料库 DATA 文件夹六份清单生成「网点辐射查询」前端分片数据。

数据来源（用户资料库 /space/d/Df67QzHHevCHIsl4LBor7C）：
  1. 福建浙江温州机关_整合_行政层级_经纬度.xlsx              → 机关清单
  2. 福建浙江温州事业单位_整合_行政层级_经纬度_20261110.xlsx   → 事业单位清单
  3. 福建温州公办民办非企业学校_整合_经纬度_行政层级_20261110.xlsx → 学校清单（按办学性质拆公办 / 民办）
  4. 福建浙江温州公立医院_整合_行政层级_经纬度_20261113.xlsx   → 公立医院清单
  5. 福建浙江温州宗教组织_整合_行政层级_经纬度_20261113.xlsx   → 宗教组织清单
  6. 福建海峡银行_91.xlsx                                    → 仅作网点总数核对，圆心取 server/data/branches.json

口径：
  - 各清单「经纬度」列均为「经度,纬度」GCJ-02；机关/学校另有独立「经度」「纬度」列，优先取独立列。
  - 只提取业务所需最小字段；法定代表人（单位负责人）与经营范围作为补充公开登记字段落前端，
    用于点击图钉后的「单位主要信息」卡；联系电话、统一社会信用代码等仍不落前端页面。
    经营范围按 120 字截断（前端折叠显示），负责人按 40 字截断；缺失一律留空、前端如实标注未列示。
  - 跨表重复主体按统一社会信用代码（缺失时按 名称+市+区县）合并；主体只归一个主类别，
    归类优先级为 宗教组织 > 医院 > 学校 > 机关 > 事业单位（学校按办学性质细分公办/民办）。
    这样公办学校、公立医院不再重复计入事业单位，统计各类别互斥、加总等于去重主体数。
  - 按地市切片，前端依查询圆外接矩形与市域包围盒相交情况按需加载，避免一次性下载全量数据。
"""
import json
import math
import os
import re
import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.normpath(os.path.join(BASE, "..", "data_library_src"))
OUT = os.path.join(BASE, "nearby_data")

CITY_ORDER = ["福州市", "厦门市", "泉州市", "漳州市", "莆田市",
              "宁德市", "龙岩市", "三明市", "南平市", "温州市"]
CITY_ALIAS = {
    "福州": "福州市", "厦门": "厦门市", "泉州": "泉州市", "漳州": "漳州市",
    "莆田": "莆田市", "宁德": "宁德市", "龙岩": "龙岩市", "三明": "三明市",
    "南平": "南平市", "温州": "温州市", "平潭": "福州市",
}
# 市中心（用于把「市=福建」等异常值按最近中心归档，仅作兜底）
CITY_CENTER = {
    "福州市": (26.074, 119.296), "厦门市": (24.480, 118.089),
    "泉州市": (24.874, 118.676), "漳州市": (24.513, 117.647),
    "莆田市": (25.454, 119.008), "宁德市": (26.665, 119.548),
    "龙岩市": (25.091, 117.030), "三明市": (26.264, 117.639),
    "南平市": (26.642, 118.178), "温州市": (27.994, 120.699),
}
# 主类别互斥位：一个主体只落一位，统计加总等于去重主体数。
# 1 机关 / 2 事业单位 / 4 公办学校 / 8 民办学校 / 16 医院 / 32 宗教组织。
CAT_BIT = {"机关": 1, "事业单位": 2, "公办学校": 4, "民办学校": 8, "医院": 16, "宗教组织": 32}
# 归类优先级（高者覆盖低者）：命中更具体类别的主体不重复计入宽泛的事业单位。
CAT_PRIORITY = {32: 6, 16: 5, 8: 4, 4: 4, 1: 3, 2: 1}
LEVEL_CODE = {"中央级": 1, "省属": 2, "市属": 3, "区县属": 4, "街镇属": 5}
LEVEL_LABEL = {"0": "未标明", "1": "中央级", "2": "省属", "3": "市属", "4": "区县属", "5": "街镇属"}
CAT_LABEL = {"1": "机关", "2": "事业单位", "4": "公办学校", "8": "民办学校",
             "16": "医院", "32": "宗教组织"}
SCHOOL_TYPE = {"幼儿园": "幼儿园", "学前教育": "幼儿园", "小学": "小学",
               "中学": "中学", "初中": "中学", "高中": "高中", "高校": "高校"}

# —— 事业单位清单按名称复发识别（仅对最终仍落 bit=2 的主体生效）——
# 事业单位清单中含大量实为学校/医院的名称，但原清单未单独归类，导致事业单位虚高、
# 学校/医院被漏计。按名称识别后改判：学校→公办学校(4)、医院→医院(16)，使统计更贴近实际。
RECLASS_SCHOOL_POS = ["学校", "小学", "中学", "幼儿园", "中专", "职校", "技校",
                      "初中", "高中", "特殊教育", "进修学校"]
RECLASS_SCHOOL_NEG = ["党校", "行政学校", "社会主义学院", "干部学院", "行政学院",
                      "培训中心", "教育中心", "讲师团", "电化教育", "老龄委"]
RECLASS_HOSP_POS = ["医院", "卫生院", "卫生服务中心", "卫生所", "医疗所", "诊所",
                    "门诊部", "疾病预防控制中心", "妇幼保健院", "疗养院", "防疫站",
                    "结核病防治所", "职业病防治所", "精神卫生中心"]
RECLASS_HOSP_NEG = ["医疗保障", "医疗基金", "医疗器械", "合作医疗", "公费医疗",
                    "卫生报", "卫生健康局", "卫生和计划生育", "医疗保险", "药品检验",
                    "食品检验", "医学科学院", "预防医学科学院"]


def reclass_by_name(name, cur_bit):
    """仅对事业单位(bit=2)主体按名称复发识别：学校→公办学校、医院→医院；其余不变。"""
    if cur_bit != 2:
        return cur_bit
    n = str(name or "")
    if any(k in n for k in RECLASS_SCHOOL_NEG):
        return 2
    if any(k in n for k in RECLASS_SCHOOL_POS):
        return 4
    if any(k in n for k in RECLASS_HOSP_NEG):
        return 2
    if any(k in n for k in RECLASS_HOSP_POS):
        return 16
    return 2

SOURCES = [
    ("福建浙江温州机关_整合_行政层级_经纬度.xlsx", "机关清单", "机关"),
    ("福建浙江温州事业单位_整合_行政层级_经纬度_20261110.xlsx", "事业单位清单", "事业单位"),
    ("福建温州公办民办非企业学校_整合_经纬度_行政层级_20261110.xlsx", "学校清单", "学校"),
    ("福建浙江温州公立医院_整合_行政层级_经纬度_20261113.xlsx", "公立医院清单", "医院"),
    ("福建浙江温州宗教组织_整合_行政层级_经纬度_20261113.xlsx", "宗教组织清单", "宗教组织"),
]

# 业务覆盖范围：福建全省 + 浙江温州行政区（GCJ-02）。
# 福建约 23.5—28.3N / 115.8—120.5E，温州约 27.0—28.5N / 119.5—121.2E；
# 上下留 0.2—0.3 度余量以容纳边界乡镇，越界者判为地理编码跨省误匹配，予以剔除。
# 注意：不按「到市中心距离」剔除——南平浦城、温州泰顺等辖区边缘距市中心逾 120km 仍属真实。
LAT_MIN, LAT_MAX = 23.3, 28.6
LNG_MIN, LNG_MAX = 115.8, 121.3

# 「坐标—登记区划」一致性：以项目自有 95 个区县中心（server/data/regions.json）为参照，
# 记录坐标若距其登记市任一区县中心均超过 80km，判为地理编码跨区误匹配，不纳入测算。
# 该判据不会误杀浦城、泰顺等辖区边缘机构（其本市中心点已在参照表内）。
REGION_FILE = os.path.join(BASE, "server", "data", "regions.json")
MATCH_MAX_KM = 80.0


def haversine(lat1, lng1, lat2, lng2):
    p = math.pi / 180
    dlat, dlng = (lat2 - lat1) * p, (lng2 - lng1) * p
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin(dlng / 2) ** 2
    return 2 * 6371.0088 * math.asin(math.sqrt(h))


def load_city_points():
    with open(REGION_FILE, encoding="utf-8") as f:
        raw = json.load(f)
    pts = {}
    for city, dists in raw.items():
        target = "福州市" if city == "平潭综合实验区" else city
        pts.setdefault(target, [])
        for pair in dists.values():
            if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                pts[target].append((float(pair[0]), float(pair[1])))
    return pts


CITY_POINTS = load_city_points()


def matches_city(lat, lng, city):
    pts = CITY_POINTS.get(city)
    if not pts:
        return True  # 无参照点时不做臆断剔除
    return min(haversine(lat, lng, p[0], p[1]) for p in pts) <= MATCH_MAX_KM


def norm_text(v, limit=None):
    s = "" if v is None else str(v).strip()
    s = s.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    s = re.sub(r"\s+", " ", s).strip()
    if s in ("-", "--", "None", "nan"):
        s = ""
    if limit and len(s) > limit:
        s = s[:limit]
    return s


def parse_coord(row, idx):
    """统一返回 (lat, lng)；三份表的「经纬度」为 经度,纬度。"""
    lat = lng = None
    if "经度" in idx and "纬度" in idx:
        try:
            lng = float(row[idx["经度"]])
            lat = float(row[idx["纬度"]])
        except (TypeError, ValueError):
            lat = lng = None
    if lat is None and "经纬度" in idx:
        raw = norm_text(row[idx["经纬度"]])
        m = re.findall(r"-?\d+(?:\.\d+)?", raw)
        if len(m) >= 2:
            try:
                lng, lat = float(m[0]), float(m[1])
            except ValueError:
                return None
    if lat is None or lng is None:
        return None
    if not (LAT_MIN <= lat <= LAT_MAX and LNG_MIN <= lng <= LNG_MAX):
        return None
    return round(lat, 6), round(lng, 6)


def norm_city(raw, lat, lng):
    c = norm_text(raw)
    if c in CITY_ALIAS:
        return CITY_ALIAS[c]
    if c in CITY_ORDER:
        return c
    # 兜底：按坐标归入最近的地市中心（如「市=福建」等异常值）
    best, bd = None, 1e18
    for city, (clat, clng) in CITY_CENTER.items():
        d = (lat - clat) ** 2 + (lng - clng) ** 2
        if d < bd:
            best, bd = city, d
    return best


def level_code(raw):
    s = norm_text(raw)
    for k, v in LEVEL_CODE.items():
        if s.startswith(k):
            return v
    return 0


def load_rows():
    import openpyxl  # 延迟导入，避免构建页面时依赖 Excel 库
    merged = {}
    stats = {}
    for fname, sheet, cat in SOURCES:
        p = os.path.join(SRC, fname)
        if not os.path.isfile(p):
            raise SystemExit("缺少数据源：" + p + "\n请先把资料库 DATA 文件夹四份 xlsx 放到：" + SRC)
        wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
        ws = wb[sheet]
        it = ws.iter_rows(values_only=True)
        hdr = list(next(it))
        idx = {h: i for i, h in enumerate(hdr) if h}
        n = excluded = mismatch = 0
        for row in it:
            if not row or len(row) < 2:
                continue
            name = norm_text(row[1], 80)
            if not name:
                continue
            n += 1
            coord = parse_coord(row, idx)
            if not coord:
                # 无坐标、伪坐标或地理编码跨省误匹配（超出福建+温州范围）均不参与测算
                excluded += 1
                continue
            lat, lng = coord
            credit = norm_text(row[idx.get("统一社会信用代码", 3)]) if "统一社会信用代码" in idx else ""
            city = norm_city(row[idx["市"]] if "市" in idx else "", lat, lng)
            if not matches_city(lat, lng, city):
                mismatch += 1
                continue
            district = norm_text(row[idx["区县"]] if "区县" in idx else "", 20)
            key = credit if len(credit) >= 15 else (name + "|" + city + "|" + district)
            addr = norm_text(row[idx["地址（注册地址）"]] if "地址（注册地址）" in idx else "", 60)
            lvl = level_code(row[idx["行政层级"]] if "行政层级" in idx else "")
            # 补充公开登记字段：单位负责人（法定代表人）与经营范围；缺失一律留空，前端如实标注未列示。
            head = norm_text(row[idx["法定代表人"]] if "法定代表人" in idx else "", 40)
            scope = norm_text(row[idx["经营范围"]] if "经营范围" in idx else "", 120)
            extra = ""
            # 归类位：学校按办学性质拆公办(4)/民办(8)，其余按主类别互斥落一位。
            if cat == "学校":
                own = norm_text(row[idx["办学性质"]]) if "办学性质" in idx else ""
                bit = CAT_BIT["民办学校"] if own == "民办" else CAT_BIT["公办学校"]
                st = SCHOOL_TYPE.get(norm_text(row[idx["学校类型"]]) if "学校类型" in idx else "", "")
                extra = ("公办" if own == "公办" else "民办" if own == "民办" else "") + ("-" + st if st else "")
            elif cat == "医院":
                bit = CAT_BIT["医院"]
                extra = "公立医院"
            elif cat == "宗教组织":
                bit = CAT_BIT["宗教组织"]
                extra = "宗教活动场所"
            else:
                bit = CAT_BIT[cat]
            rec = merged.get(key)
            if rec is None:
                merged[key] = {
                    "n": name, "c": bit, "l": lvl, "d": district,
                    "a": addr, "y": lat, "x": lng, "e": extra, "city": city,
                    "h": head, "b": scope,
                }
            else:
                # 互斥归类：优先级更高者覆盖（如学校/医院覆盖事业单位），杜绝重复计数。
                if CAT_PRIORITY.get(bit, 0) > CAT_PRIORITY.get(rec["c"], 0):
                    rec["c"] = bit
                if len(addr) > len(rec["a"]):
                    rec["a"] = addr
                if lvl and (not rec["l"] or lvl < rec["l"]):
                    rec["l"] = lvl
                if extra and not rec["e"]:
                    rec["e"] = extra
                # 补充字段：取非空且更长者，避免跨表合并时丢失负责人/经营范围。
                if head and len(head) > len(rec.get("h", "")):
                    rec["h"] = head
                if scope and len(scope) > len(rec.get("b", "")):
                    rec["b"] = scope
        stats[cat] = {"rows": n, "excluded": excluded, "mismatch": mismatch}
        wb.close()
    # 复发识别：跨表合并后，对仍落事业单位(bit=2)的主体按名称补漏，
    # 名称明确为学校/医院者改判对应类别，避免事业单位虚高、学校/医院漏计。
    reclass_n = {"school": 0, "hosp": 0}
    for rec in merged.values():
        new_bit = reclass_by_name(rec["n"], rec["c"])
        if new_bit != rec["c"]:
            if new_bit == 4:
                reclass_n["school"] += 1
                if not rec.get("e"):
                    rec["e"] = "公办(名称识别)"
            elif new_bit == 16:
                reclass_n["hosp"] += 1
                if not rec.get("e"):
                    rec["e"] = "医院(名称识别)"
            rec["c"] = new_bit
    print("名称复发识别：事业单位→学校 %d 家、→医院 %d 家" % (reclass_n["school"], reclass_n["hosp"]))
    return merged, stats


# 四层区域（按「登记城市 + 区划 + 行政层级」互斥归类，四区加总等于去重主体数）：
#   0 福州等九地市（九个福建地市）—— 登记城市属九地市，行政层级为市属(3)及以上(1/2/3)
#   1 温州等市级（浙江市级）—— 登记城市为浙江市级（本数据仅含温州市）
#   2 区县及 —— 行政层级为区县属(4)（登记到区县级）
#   3 街道/乡镇等 —— 行政层级为街镇属(5)（登记到街道/乡镇级）
# 中央级(1)/省属(2)机构按其登记城市归入对应地市区域；未标明层级(0)主体按登记城市归位。
# 机构类别取主类别互斥位（机关1/事业单位2/公办学校4/民办学校8/医院16/宗教组织32）。
REGION_NAMES = {0: "福州等九地市", 1: "温州等市级", 2: "区县及", 3: "街道/乡镇等"}
REGION_KEYS = {0: "nineCities", 1: "wenzhouCities", 2: "county", 3: "streetTown"}
CAT_ORDER = [1, 2, 4, 8, 16, 32]  # 与 CAT_BITS 一致，主类别互斥顺序
NINE_CITIES = ["福州市", "厦门市", "泉州市", "漳州市", "莆田市",
               "宁德市", "龙岩市", "三明市", "南平市"]


def _region_of(rec):
    lvl = rec["l"]
    city = rec.get("city", "") or ""
    if lvl == 4:
        return 2
    if lvl == 5:
        return 3
    if lvl in (1, 2, 3):
        return 0 if city in NINE_CITIES else 1
    # 未标明层级(0)：按登记城市归位到九地市 / 温州等市级
    return 0 if city in NINE_CITIES else 1


def build_region_stats(merged):
    """统计：四层区域 × 机构类别数量矩阵（行=四层区域，列=主类别互斥位，加总等于主体总数）。"""
    matrix = [[0] * len(CAT_ORDER) for _ in REGION_NAMES]
    for rec in merged.values():
        reg = _region_of(rec)
        bit = rec.get("c", 0)
        for i, k in enumerate(CAT_ORDER):
            if k == bit:
                matrix[reg][i] += 1
    regions = [{"region": REGION_KEYS[reg], "name": REGION_NAMES[reg], "idx": reg}
               for reg in sorted(REGION_NAMES)]
    return {
        "regions": regions,
        "matrix": matrix,
        "total": len(merged),
        "note": "按「登记城市 + 区划 + 行政层级」将主体归入四层区域，并按机构主类别（机关 / 事业单位 / 公办学校 / 民办学校 / 医院 / 宗教组织，互斥、加总等于主体总数）统计数量；"
                "中央级 / 省属机构按登记城市归入对应地市区域，未标明层级主体按登记城市归位。数据来源为资料库 DATA 文件夹五份含经纬度整合清单"
                "（按统一社会信用代码去重后 5.15 万余家主体，GCJ-02），仅列示公开登记信息，仅供行内政务合作分类参考。",
    }


def main():
    merged, stats = load_rows()
    buckets = {c: [] for c in CITY_ORDER}
    for rec in merged.values():
        buckets[rec["city"]].append([
            rec["n"], rec["c"], rec["l"], rec["d"], rec["a"], rec["y"], rec["x"], rec["e"],
            rec.get("h", ""), rec.get("b", "")
        ])

    os.makedirs(OUT, exist_ok=True)
    cities = []
    total_bytes = 0
    for i, city in enumerate(CITY_ORDER):
        rows = buckets[city]
        rows.sort(key=lambda r: r[0])
        lats = [r[5] for r in rows]
        lngs = [r[6] for r in rows]
        bbox = [min(lats), max(lats), min(lngs), max(lngs)] if rows else [0, 0, 0, 0]
        js = ("window.NEARBY_CHUNK=window.NEARBY_CHUNK||{};"
              "window.NEARBY_CHUNK[%d]=%s;\n" %
              (i, json.dumps(rows, ensure_ascii=False, separators=(",", ":"))))
        fp = os.path.join(OUT, "c%d.js" % i)
        with open(fp, "w", encoding="utf-8", newline="\n") as f:
            f.write(js)
        total_bytes += len(js.encode("utf-8"))
        cities.append({
            "i": i, "name": city, "file": "c%d.js" % i,
            "count": len(rows), "bbox": [round(v, 6) for v in bbox],
        })

    cat_totals = {}
    for rec in merged.values():
        cat_totals[str(rec["c"])] = cat_totals.get(str(rec["c"]), 0) + 1

    manifest = {
        "generated": datetime.date.today().isoformat(),
        "source": "资料库 DATA 文件夹：机关 / 事业单位 / 学校 / 公立医院 / 宗教组织五份含经纬度清单（启信宝公开登记信息整合）",
        "coordSystem": "GCJ-02",
        "total": len(merged),
        "sourceStats": stats,
        "catTotals": cat_totals,
        "scope": {"lat": [LAT_MIN, LAT_MAX], "lng": [LNG_MIN, LNG_MAX],
                  "cityMatchMaxKm": MATCH_MAX_KM,
                  "note": "仅保留福建全省与浙江温州行政区范围内的坐标，并以项目自有 95 个区县中心"
                          "校验坐标与登记市一致性（阈值 %g km）；无坐标、伪坐标及跨区误匹配记录"
                          "不参与测算，不臆造坐标。" % MATCH_MAX_KM},
        "dedup": "跨表重复主体按统一社会信用代码合并（缺失时按 名称+市+区县）；主体只归一个主类别，"
                 "优先级 宗教组织>医院>学校>机关>事业单位，学校按办学性质分公办/民办，"
                 "公办学校与公立医院不再重复计入事业单位，各类别互斥、加总等于去重主体数。",
        "cities": cities,
        "regionStats": build_region_stats(merged),
        "levelLabels": LEVEL_LABEL,
        "catLabels": CAT_LABEL,
        "extraFields": "分片行索引 8=单位负责人（法定代表人，截断 40 字）、9=经营范围/业务范围（截断 120 字）；"
                       "均为公开登记信息，缺失留空，前端如实标注未列示，仅供行内政务合作走访参考。",
        "disclaimer": "仅列示公开登记的机构名称、类别、行政层级、区划、注册地址、经纬度，"
                      "以及单位负责人（法定代表人）与经营范围；负责人为公开登记信息，不代表现任实际负责人，"
                      "以官方任免文件为准；地址以登记地址为准，坐标部分来自公开地图地理编码（含少量粗粒度定位），"
                      "距离为经纬度直线距离估算，仅供行内政务合作位置参考。",
    }
    with open(os.path.join(OUT, "manifest.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(manifest, f, ensure_ascii=False, separators=(",", ":"))

    print("数据源统计：")
    for cat, s in stats.items():
        print("  %-6s 行=%6d 剔除(无坐标/越界)=%4d 跨区误匹配=%4d" %
              (cat, s["rows"], s["excluded"], s["mismatch"]))
    print("去重合并后主体数：%d" % len(merged))
    print("互斥分类统计（加总应等于主体数）：")
    for bit, name in [(1, "机关"), (2, "事业单位"), (4, "公办学校"),
                      (8, "民办学校"), (16, "医院"), (32, "宗教组织")]:
        print("  %-6s %6d" % (name, cat_totals.get(str(bit), 0)))
    print("  加总   %6d" % sum(cat_totals.values()))
    rs = build_region_stats(merged)
    print("四层区域 × 机构类别统计（行=区域，列=类别，加总应等于主体数）：")
    for reg in rs["regions"]:
        row = rs["matrix"][reg["idx"]]
        parts = " ".join(str(row[i]) for i in range(len(CAT_ORDER)))
        print("  %-14s %s" % (reg["name"], parts))
    print("  四区加总 %6d（应等于主体数 %d）" %
          (sum(sum(r) for r in rs["matrix"]), rs["total"]))
    print("分片文件合计：%.2f MB" % (total_bytes / 1024 / 1024))
    for c in cities:
        print("  c%-2d %-5s %6d 条  bbox=%s" %
              (c["i"], c["name"], c["count"], [round(v, 3) for v in c["bbox"]]))
    print("输出目录：" + OUT)


if __name__ == "__main__":
    main()
