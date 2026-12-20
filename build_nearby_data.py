# -*- coding: utf-8 -*-
"""由资料库 DATA 文件夹「机构整合总表」生成「网点辐射查询」前端分片数据。

数据来源（12 来源合并 · 按统一社会信用代码去重）：
  机构整合总表_行政层级_经纬度_街道_20261220_merged.xlsx（主表 124511 行 × 35 列）
  - 2026-12-20 数据更新：以新清单 20261220（124511 行 × 31 列，字段更新）为主体基准，
    按统一社会信用代码从旧表 20261208 继承「经纬度/坐标来源/解析精度/街道」四列（生成脚本
    merge_master_20261220.py）；新表独有主体（7500 条，多为社会组织/协会）无历史坐标，留空纳入统计。
  - 新表「来源企业类型」已把学校/医院并入「事业单位」，由下方 reclass_by_name 按名称复发改判恢复类别。
  - 圆心仍取 server/data/branches.json（91 家网点）。

口径（2026-12-12 升级：6 类 → 12 类）：
  - 「经纬度」列为「经度,纬度」GCJ-02，沿用总表坐标与坐标来源/解析精度。
  - 只提取业务所需最小字段；法定代表人（单位负责人）与经营范围作为补充公开登记字段落前端，
    经营范围按 120 字截断（前端折叠显示），负责人按 40 字截断；缺失一律留空、前端如实标注未列示。
  - 12 类互斥：总表「来源企业类型」一行一类、跨表同码去重；其中事业单位清单内实为学校/医院的
    主体（总表未逐条修正）按名称复发改判为公办校(4)/医院(16)，其余一对一映射类别位，
    统计加总仍等于去重主体数。
  - 无坐标主体（约 1.4 万行，多为机关原始源重建未编码）：坐标字段写 null 后同样写入地市分片，
    确保区域统计与点击下钻口径一致；半径查询/地图在前端跳过空坐标主体，不参与距离测算。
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
# 前 6 位沿用旧口径（兼容历史链接/书签），后 6 位为 12 类升级新增。
CAT_BIT = {
    "党政机关": 1, "事业单位": 2, "公立学校": 4, "民办非企": 8,
    "公立医院": 16, "宗教组织": 32, "社会团体": 64, "社会组织": 128,
    "村居委": 256, "经济合作社": 512, "律所": 1024, "基金会": 2048,
}
# 前端展示名（类别位→短名/全称）与颜色，写进 manifest 供前端读取，避免多处硬编码。
CAT_LABEL = {
    "1": "机关", "2": "事业单位", "4": "公立学校", "8": "民办非企",
    "16": "公立医院", "32": "宗教组织", "64": "社会团体", "128": "社会组织",
    "256": "村居委", "512": "经济合作社", "1024": "律所", "2048": "基金会",
}
CAT_SHORT = {
    "1": "机关", "2": "事业", "4": "公办校", "8": "民非",
    "16": "医院", "32": "宗教", "64": "社团", "128": "社组",
    "256": "村居委", "512": "合作社", "1024": "律所", "2048": "基金会",
}
CAT_COLOR = {
    "1": "#e05345", "2": "#1a5bb8", "4": "#1f9d57", "8": "#0f9e78",
    "16": "#c0397a", "32": "#8a5a2b", "64": "#7b5cc4", "128": "#b8860b",
    "256": "#2e8b8b", "512": "#c96a2b", "1024": "#4a6fb5", "2048": "#9c4a8a",
    "0": "#8a97aa",
}
CAT_ORDER = [1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, 2048]
# 2026-12-20：新表 20261220 已剔除「未标明」层级，实际仅 4 级；并统一用「中央属」表述。
LEVEL_CODE = {"中央属": 1, "中央级": 1, "省属": 2, "市属": 3, "区县属": 4, "街镇属": 5}
LEVEL_LABEL = {"1": "中央属", "2": "省属", "3": "市属", "4": "区县属"}
SCHOOL_TYPE = {"幼儿园": "幼儿园", "学前教育": "幼儿园", "小学": "小学",
               "中学": "中学", "初中": "中学", "高中": "高中", "高校": "高校"}

# —— 公办校学段（仅对 bit=4 主体赋值，写成分片 row[11]）——
# 展示顺序：大学/高职 → 高中 → 初中 → 小学 → 幼儿园 → 其他。
# 口径说明：源数据无学段列，按名称关键词识别；「XX中学」多为完全中学，
# 其中「第X中学/实验/外国语/附属」归高中，明确的「初级中学/初中」归初中，
# 其余「XX中学」归初中；无法判断的「XX学校/实验学校」归其他。
SEG_ORDER = [1, 2, 3, 4, 5, 0]  # 展示顺序：大学高职/高中/初中/小学/幼儿园/其他
SEG_LABEL = {"0": "其他", "1": "大学/高职", "2": "高中", "3": "初中", "4": "小学", "5": "幼儿园"}
SEG_POS_UNI = ["大学", "学院", "高校", "职业技术", "技师", "中专", "中职", "高职", "高等", "中等职业"]
SEG_POS_KG = ["幼儿园", "幼稚园", "学前"]
SEG_POS_PRIM = ["小学"]
# 职教强标识：中专/中职/高职/职业高中等归「大学/高职」。优先于中小学词，
# 避免「XX职业中专学校（XX第X中学）」这类双牌校被括号别名带进中学组。
SEG_POS_VOC = ["中专", "中职", "高职", "职业技术", "技师", "中等职业",
               "职业中专", "职业学校", "职业高中", "职业高级", "职业中学"]


def school_seg(name, cur_bit):
    """仅对公办校(bit=4)按名称判定学段码；其余主体返回0。

    判定优先级：先按具体办学层次词（幼儿园→小学→初中→中学/高中）判定，
    高校/职教关键词只作兜底。这样「XX大学/学院附属X小学/中学/幼儿园」
    由后缀决定学段，不会被名称中出现的「大学/学院」误判为高校，例如
    「福建省福州教育学院附属第二小学」应归小学(4)而非大学/高职(1)。
    """
    if cur_bit != 4:
        return 0
    n = str(name or "")
    # 1) 幼儿园（含学前/幼稚园）
    if any(k in n for k in SEG_POS_KG):
        return 5
    # 2) 职教强标识（中专/职高/技师等）归大学/高职，先于中小学词判定
    if any(k in n for k in SEG_POS_VOC):
        return 1
    # 3) 小学（含「XX大学/学院附属X小学」）
    if "小学" in n:
        return 4
    # 3) 初中
    if "初级中学" in n or "初中" in n:
        return 3
    # 4) 中学/高中：第X中学、实验/外国语/附属/高级/完全中学 → 高中，其余 → 初中
    if "中学" in n or "高中" in n or "高级中" in n:
        import re as _re
        if _re.search(r"第[一二三四五六七八九十百0-9]+中学", n) or any(
                k in n for k in ("实验", "外国语", "附属", "高级", "完全中学")):
            return 2
        return 3
    # 5) 高校/职教兜底：大学、学院、职业技术、技师、中专、高职等
    if any(k in n for k in SEG_POS_UNI):
        return 1
    return 0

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


MASTER_FILE = "机构整合总表_行政层级_经纬度_街道_20261220_merged.xlsx"


def load_rows():
    """读取机构整合总表：返回 (all_recs, geo_recs, stats)。
    all_recs   —— 全部去重主体（含无坐标），用于区域统计总量
    geo_recs   —— 其中有有效坐标的主体，用于地市分片（半径查询/地图）
    """
    import openpyxl  # 延迟导入，避免构建页面时依赖 Excel 库
    p = os.path.join(SRC, MASTER_FILE)
    if not os.path.isfile(p):
        raise SystemExit("缺少数据源：" + p + "\n请把机构整合总表 xlsx 放到：" + SRC)
    wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
    ws = wb["整合总表"]
    it = ws.iter_rows(values_only=True)
    hdr = list(next(it))
    idx = {h: i for i, h in enumerate(hdr) if h}
    stats = {}
    all_recs = {}
    n = no_coord = mismatch = unknown_cat = 0
    for row in it:
        if not row or len(row) < 2:
            continue
        name = norm_text(row[1], 80)
        if not name:
            continue
        n += 1
        st = norm_text(row[idx["来源企业类型"]] if "来源企业类型" in idx else "")
        bit = CAT_BIT.get(st)
        if bit is None:
            unknown_cat += 1
            continue
        # 事业单位清单中含大量实为学校/医院的名称（如「福建省福州第一中学」来源类型仍为
        # 「事业单位」），总表并未逐条修正。这里按名称复发识别补判：学校→公办校(4)、
        # 医院→医院(16)，保证类别×层级交叉统计与实际机构性质一致。仅对 bit=2 生效。
        bit = reclass_by_name(name, bit)
        credit = norm_text(row[idx["统一社会信用代码"]]) if "统一社会信用代码" in idx else ""
        city_raw = norm_text(row[idx["市"]]) if "市" in idx else ""
        district = norm_text(row[idx["区县"]] if "区县" in idx else "", 20)
        addr = norm_text(row[idx["地址（注册地址）"]] if "地址（注册地址）" in idx else "", 60)
        lvl = level_code(row[idx["行政层级"]] if "行政层级" in idx else "")
        head = norm_text(row[idx["法定代表人"]] if "法定代表人" in idx else "", 40)
        scope = norm_text(row[idx["经营范围"]] if "经营范围" in idx else "", 120)
        street = norm_text(row[idx["街道/乡镇具体名称"]] if "街道/乡镇具体名称" in idx else "", 30)
        coord = parse_coord(row, idx)
        lat = lng = None
        city = norm_city(city_raw, 0, 0)  # 无坐标时按名称兜底
        key = credit if len(credit) >= 15 else (name + "|" + city + "|" + district)
        if coord:
            lat, lng = coord
            city = norm_city(city_raw, lat, lng)
            if not matches_city(lat, lng, city):
                mismatch += 1
                lat = lng = None  # 跨区误匹配：降级为无坐标，仍纳入统计
        if lat is None:
            no_coord += 1
        extra = st  # 类别短注：直接记来源类型，前端可展示
        rec = all_recs.get(key)
        if rec is None:
            all_recs[key] = {
                "n": name, "c": bit, "l": lvl, "d": district,
                "a": addr, "y": lat, "x": lng, "e": extra, "city": city,
                "h": head, "b": scope, "s": street,
            }
        else:
            # 总表已跨表去重，此处仅兜底：同类合并取更长字段；类别不同按位取更具体（数值大）者。
            if bit > rec["c"]:
                rec["c"] = bit
            if len(addr) > len(rec["a"]):
                rec["a"] = addr
            if lvl and (not rec["l"] or lvl < rec["l"]):
                rec["l"] = lvl
            if rec["y"] is None and lat is not None:
                rec["y"], rec["x"], rec["city"] = lat, lng, city
            if head and len(head) > len(rec.get("h", "")):
                rec["h"] = head
            if scope and len(scope) > len(rec.get("b", "")):
                rec["b"] = scope
            if street and not rec.get("s"):
                rec["s"] = street
        stt = stats.setdefault(st, {"rows": 0, "noCoord": 0})
        stt["rows"] += 1
        if lat is None:
            stt["noCoord"] += 1
    wb.close()
    geo_recs = {k: v for k, v in all_recs.items() if v["y"] is not None}
    print("总表读取：%d 行，去重后 %d 主体；无坐标 %d（纳入统计不入分片），跨区误匹配 %d，未知类别 %d" %
          (n, len(all_recs), no_coord, mismatch, unknown_cat))
    return all_recs, geo_recs, stats


# 四层区域（按「登记城市 + 区划 + 行政层级」互斥归类，四区加总等于去重主体数）：
#   0 福州等九地市（九个福建地市）—— 登记城市属九地市，行政层级为市属(3)及以上(1/2/3)
#   1 温州等市级（浙江市级）—— 登记城市为浙江市级（本数据仅含温州市）
#   2 区县及 —— 行政层级为区县属(4)（登记到区县级）
#   3 街道/乡镇等 —— 行政层级为街镇属(5)（登记到街道/乡镇级）
# 中央级(1)/省属(2)机构按其登记城市归入对应地市区域；未标明层级(0)主体按登记城市归位。
# 机构类别取主类别互斥位（机关1/事业单位2/公办学校4/民办学校8/医院16/宗教组织32）。
REGION_NAMES = {0: "福州等九地市", 1: "温州等市级", 2: "区县及", 3: "街道/乡镇等"}
REGION_KEYS = {0: "nineCities", 1: "wenzhouCities", 2: "county", 3: "streetTown"}
# CAT_ORDER 已在类别常量区定义为 12 类互斥顺序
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
        "note": "按「登记城市 + 区划 + 行政层级」将主体归入四层区域，并按机构主类别（机关 / 事业单位 / 公立学校 / 民办非企 / 公立医院 / 宗教组织 / 社会团体 / 社会组织 / 村居委 / 经济合作社 / 律所 / 基金会，12 类互斥、加总等于主体总数）统计数量；"
                "中央级 / 省属机构按登记城市归入对应地市区域，未标明层级主体按登记城市归位。数据来源为资料库 DATA 文件夹「机构整合总表」"
                "（12 来源按统一社会信用代码去重，GCJ-02），含无坐标主体，仅列示公开登记信息，仅供行内政务合作分类参考。",
    }


def main():
    all_recs, geo_recs, stats = load_rows()
    buckets = {c: [] for c in CITY_ORDER}
    # 2026-12-15 修复：分片纳入全量主体（含无坐标），使「区域统计」与「点击下钻明细」口径一致。
    # 无坐标主体（y=None）坐标字段写 None，前端半径查询须跳过（见 build_index.py runRadius 守卫），
    # 但区域统计与明细反查（仅用 n/c/d/a 字段）不受影响。
    for rec in all_recs.values():  # 全量主体入分片：有坐标用于半径/地图，无坐标仅用于统计与明细
        if rec["city"] not in buckets:
            continue
        buckets[rec["city"]].append([
            rec["n"], rec["c"], rec["l"], rec["d"], rec["a"], rec["y"], rec["x"], rec["e"],
            rec.get("h", ""), rec.get("b", ""), rec.get("s", ""),
            school_seg(rec["n"], rec["c"])
        ])

    os.makedirs(OUT, exist_ok=True)
    cities = []
    total_bytes = 0
    for i, city in enumerate(CITY_ORDER):
        rows = buckets[city]
        rows.sort(key=lambda r: r[0])
        # bbox 仅用有坐标主体计算（无坐标主体不参与地图视野判断与半径测算）
        lats = [r[5] for r in rows if r[5] is not None]
        lngs = [r[6] for r in rows if r[6] is not None]
        bbox = [min(lats), max(lats), min(lngs), max(lngs)] if lats and lngs else [0, 0, 0, 0]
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
    for rec in all_recs.values():  # 统计口径用全量（含无坐标）
        cat_totals[str(rec["c"])] = cat_totals.get(str(rec["c"]), 0) + 1

    manifest = {
        "generated": datetime.date.today().isoformat(),
        "source": "资料库 DATA 文件夹「机构整合总表」（12 来源按统一社会信用代码去重，GCJ-02）",
        "coordSystem": "GCJ-02",
        "total": len(all_recs),
        "geoTotal": len(geo_recs),
        "noCoordTotal": len(all_recs) - len(geo_recs),
        "sourceStats": stats,
        "catTotals": cat_totals,
        "scope": {"lat": [LAT_MIN, LAT_MAX], "lng": [LNG_MIN, LNG_MAX],
                  "cityMatchMaxKm": MATCH_MAX_KM,
                  "note": "仅保留福建全省与浙江温州行政区范围内的坐标，并以项目自有 95 个区县中心"
                          "校验坐标与登记市一致性（阈值 %g km）；跨区误匹配记录降级为无坐标、"
                          "不参与半径测算，不臆造坐标。" % MATCH_MAX_KM},
        "dedup": "机构整合总表已跨 11 个来源按统一社会信用代码去重；12 类主体互斥、加总等于去重主体数。"
                 "本脚本按「来源企业类型」一对一映射 12 类（党政机关→机关、公立学校、民办非企、公立医院等）。",
        "cities": cities,
        "regionStats": build_region_stats(all_recs),
        "levelLabels": LEVEL_LABEL,
        "catLabels": CAT_LABEL,
        "catShort": CAT_SHORT,
        "catColors": CAT_COLOR,
        "catOrder": CAT_ORDER,
        "extraFields": "分片行索引 8=单位负责人（法定代表人，截断 40 字）、9=经营范围/业务范围（截断 120 字）、"
                       "10=街道/乡镇具体名称（源表登记，无法解析留空）；均为公开登记信息，缺失留空，前端如实标注未列示，仅供行内政务合作走访参考。",
        "disclaimer": "仅列示公开登记的机构名称、类别、行政层级、区划、注册地址、经纬度，"
                      "以及单位负责人（法定代表人）与经营范围；负责人为公开登记信息，不代表现任实际负责人，"
                      "以官方任免文件为准；地址以登记地址为准，坐标部分来自公开地图地理编码（含少量粗粒度定位），"
                      "距离为经纬度直线距离估算，仅供行内政务合作位置参考。",
    }
    with open(os.path.join(OUT, "manifest.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(manifest, f, ensure_ascii=False, separators=(",", ":"))

    print("数据源统计（来源企业类型）：")
    for cat, s in sorted(stats.items(), key=lambda x: -x[1]["rows"]):
        print("  %-8s 行=%6d 无坐标=%5d" % (cat, s["rows"], s["noCoord"]))
    print("去重主体数：%d（有坐标 %d 入分片 / 无坐标 %d 仅入统计）" %
          (len(all_recs), len(geo_recs), len(all_recs) - len(geo_recs)))
    print("互斥分类统计（12 类加总应等于主体数）：")
    for bit in CAT_ORDER:
        print("  %-8s %6d" % (CAT_LABEL[str(bit)], cat_totals.get(str(bit), 0)))
    print("  加总     %6d" % sum(cat_totals.values()))
    rs = build_region_stats(all_recs)
    print("四层区域 × 机构类别统计（行=区域，列=12 类，加总应等于主体数）：")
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
